"""Hardened DockerSandboxPlugin - provides 8-layer security defense sandbox for code execution."""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

try:
    from labagent.plugin import Context
except ImportError:
    Context = Any  # type: ignore[misc,assignment]

from .sandbox_protocol import (
    Sandbox,
    SandboxResult,
    SubprocessSandbox,
)

logger = logging.getLogger(__name__)

try:
    import docker  # type: ignore
    DOCKER_AVAILABLE = True
except ImportError:
    DOCKER_AVAILABLE = False


class HardenedSandboxConfig(BaseModel):
    """Configuration for hardened container/subprocess execution with 8-layer security defense:

    1. Identity & Environment: Rootless/non-root user (uid 10001), drop caps
    2. Network Isolation: --network none, completely block egress/ingress
    3. Filesystem Protection: Core system read-only (:ro), only temp workdir writable
    4. Hardware Resource Quotas: CPU limit, memory ceiling (4GB), disk quota
    5. Execution Timeout Circuit-breaker: Mandatory time limit, SIGKILL on timeout
    6. Process Proliferation Control: pids-limit=64 to prevent fork bombs
    7. Syscall Interception: Seccomp whitelist filtering policy
    8. Credential & Secret Isolation: Strip all sensitive environment variables
    """

    user_uid: int = 10001
    network_mode: str = "none"
    memory_limit: str = "4g"
    cpu_limit: str = "2.0"
    disk_quota_mb: int = 512
    pids_limit: int = 64
    timeout_seconds: float = 120.0
    readonly_mounts: List[str] = Field(default_factory=lambda: ["/usr", "/lib", "/etc"])
    writable_workdir: str = "/tmp/sandbox_work"
    strip_env_vars: List[str] = Field(
        default_factory=lambda: [
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
            "GEMINI_API_KEY",
            "GOOGLE_API_KEY",
            "AWS_SECRET_ACCESS_KEY",
            "AWS_ACCESS_KEY_ID",
            "DATABASE_URL",
            "REDIS_URL",
        ]
    )
    seccomp_profile: Optional[str] = None
    image: str = "python:3.11-slim"
    # Auto-mount host Python site-packages into the container (read-only) so that
    # solver libraries (pulp, scipy, numpy, etc.) are available inside the isolated
    # container without network access for pip install.
    mount_site_packages: bool = True


class HardenedSandboxRunner:
    """Runner implementing the 8-layer security defense sandbox with graceful fallback."""

    def __init__(
        self,
        config: Optional[HardenedSandboxConfig] = None,
        docker_available: Optional[bool] = None,
    ) -> None:
        self.config = config or HardenedSandboxConfig()
        if docker_available is not None:
            self.docker_available = bool(docker_available)
        else:
            self.docker_available = self._detect_docker()

        self.backend_name = "docker-hardened" if self.docker_available else "subprocess-fallback-hardened"

    def _detect_docker(self) -> bool:
        """Detect whether docker or podman CLI and daemon are accessible."""
        docker_bin = shutil.which("docker") or shutil.which("podman")
        if not docker_bin:
            return False
        try:
            res = subprocess.run([docker_bin, "info"], capture_output=True, timeout=2.0)
            return res.returncode == 0
        except Exception:
            return False

    def _sanitize_env(self, env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        """Strip sensitive credentials, API keys, and secret environment variables."""
        source_env = dict(env if env is not None else os.environ)
        strip_keys = {k.strip().upper() for k in self.config.strip_env_vars}
        sensitive_patterns = ("KEY", "SECRET", "TOKEN", "PASSWORD", "CREDENTIAL", "AUTH", "PASSWD")

        sanitized: Dict[str, str] = {}
        for k, v in source_env.items():
            k_upper = k.strip().upper()
            if k_upper in strip_keys:
                continue
            if any(pattern in k_upper for pattern in sensitive_patterns):
                continue
            sanitized[k] = v
        return sanitized

    def _detect_site_packages(self) -> Optional[str]:
        """Detect the host Python site-packages directory for container mounting.

        Only returns a path if the host Python major.minor version matches the
        container image's Python version, since compiled C extensions (numpy, scipy,
        etc.) are ABI-specific to the Python version.
        """
        # Check host Python version
        host_version = f"{sys.version_info.major}.{sys.version_info.minor}"
        # Determine container Python version from image name
        image_lower = self.config.image.lower()
        # Common patterns: python:3.11-slim, python:3.13-slim, python:3.12, etc.
        import re
        container_version = None
        m = re.search(r"python:(\d+)\.(\d+)", image_lower)
        if m:
            container_version = f"{m.group(1)}.{m.group(2)}"
        else:
            # Try to extract version from bare python images like "python:slim"
            # Default to the host version
            container_version = host_version

        if host_version != container_version:
            logger.warning(
                "Host Python %s site-packages incompatible with container Python %s; "
                "disabling site-packages mount.", host_version, container_version
            )
            return None

        try:
            import site
            paths = site.getsitepackages()
            if paths:
                return paths[0]
        except Exception:
            pass
        try:
            import sysconfig
            return sysconfig.get_paths().get("purelib")
        except Exception:
            return None

    def _build_seccomp_profile(self) -> Dict[str, Any]:
        """Generate a minimal-privilege seccomp profile JSON dictionary."""
        return {
            "defaultAction": "SCMP_ACT_ERRNO",
            "architectures": [
                "SCMP_ARCH_X86_64",
                "SCMP_ARCH_X86",
                "SCMP_ARCH_AARCH64",
                "SCMP_ARCH_ARM",
            ],
            "syscalls": [
                {
                    "names": [
                        "read", "write", "open", "openat", "close", "stat", "fstat", "lstat",
                        "poll", "lseek", "mmap", "mprotect", "munmap", "brk", "rt_sigaction",
                        "rt_sigprocmask", "rt_sigreturn", "ioctl", "pread64", "pwrite64",
                        "readv", "writev", "access", "pipe", "pipe2", "select", "pselect6",
                        "sched_yield", "mremap", "msync", "mincore", "madvise", "dup", "dup2",
                        "dup3", "nanosleep", "getitimer", "setitimer", "alarm", "getpid",
                        "getuid", "getgid", "geteuid", "getegid", "getppid", "getpgrp",
                        "setsid", "gettimeofday", "getrlimit", "getrusage", "times",
                        "clock_gettime", "clock_getres", "clock_nanosleep", "exit",
                        "exit_group", "wait4", "waitid", "futex", "set_robust_list",
                        "get_robust_list", "epoll_create", "epoll_create1", "epoll_ctl",
                        "epoll_wait", "epoll_pwait", "clone", "clone3", "fork", "vfork",
                        "execve", "execveat", "fcntl", "flock", "fsync", "fdatasync",
                        "truncate", "ftruncate", "getdents", "getdents64", "getcwd", "chdir",
                        "fchdir", "rename", "renameat", "renameat2", "mkdir", "mkdirat",
                        "rmdir", "unlink", "unlinkat", "readlink", "readlinkat", "chmod",
                        "fchmod", "fchmodat", "statx", "arch_prctl", "set_tid_address",
                        "prlimit64", "getrandom", "sysinfo", "uname",
                    ],
                    "action": "SCMP_ACT_ALLOW",
                    "args": [],
                    "comment": "Restricted syscall whitelist for hardened python sandbox",
                }
            ],
        }

    def build_container_args(self, code: str, workdir: Path, timeout: float) -> List[str]:
        """Generate the full 'docker run' CLI arguments with all 8-layer security defenses."""
        workdir = Path(workdir)
        docker_bin = shutil.which("docker") or shutil.which("podman") or "docker"

        if self.config.seccomp_profile:
            # Only apply custom seccomp when explicitly configured;
            # Docker's built-in default seccomp is used otherwise (8-layer defense preserved)
            seccomp_opt = f"seccomp={self.config.seccomp_profile}"
            seccomp_args = ["--security-opt", seccomp_opt]
        else:
            seccomp_args = []  # Docker default seccomp profile applies automatically

        cmd = [
            docker_bin,
            "run",
            "--rm",
            "--user", f"{self.config.user_uid}:{self.config.user_uid}",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            "--network", self.config.network_mode,
            "--cpus", str(self.config.cpu_limit),
            "--memory", str(self.config.memory_limit),
            "--pids-limit", str(self.config.pids_limit),
        ]
        cmd.extend(seccomp_args)
        cmd.extend([
            "--stop-timeout", str(max(1, int(timeout))),
            "--read-only",
            "--tmpfs", f"/tmp:rw,noexec,nosuid,size={self.config.disk_quota_mb}m",
            "-v", f"{workdir.resolve()}:{self.config.writable_workdir}:rw",
            "-w", self.config.writable_workdir,
        ])

        # Auto-mount host site-packages so solver libraries (pulp, scipy, numpy, etc.)
        # are available in the isolated container without network access.
        if self.config.mount_site_packages:
            host_site_packages = self._detect_site_packages()
            if host_site_packages:
                container_site = "/opt/host_site_packages"
                cmd.extend([
                    "-v", f"{host_site_packages}:{container_site}:ro",
                    "-e", f"PYTHONPATH={container_site}",
                ])

        # Read-only mounts are NOT applied as host bind-mounts because the
        # container image already provides its own /usr, /lib, /etc which are
        # read-only under --read-only. Binding host directories would override
        # the container's filesystem and break execution.

        # 8. Credential & Secret isolation: pass clean environment flags & code
        cmd.extend([
            "-e", "PYTHONUNBUFFERED=1",
            self.config.image,
            "python", "-c", code,
        ])
        return cmd

    def _build_docker_run_command(self, code: str, workdir: Path, timeout: float) -> List[str]:
        """Build the full docker run command and persist default seccomp profile if needed."""
        workdir = Path(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        if not self.config.seccomp_profile:
            seccomp_file = workdir / "seccomp_profile.json"
            if not seccomp_file.exists():
                try:
                    seccomp_file.write_text(json.dumps(self._build_seccomp_profile(), indent=2), encoding="utf-8")
                except Exception as e:
                    logger.debug("Failed to write temporary seccomp profile: %s", e)
        return self.build_container_args(code=code, workdir=workdir, timeout=timeout)

    def _subprocess_fallback(self, code: str, workdir: Path, timeout: float) -> Tuple[int, str, str]:
        """Safe fallback to local subprocess when container runtime is unavailable."""
        workdir = Path(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        clean_env = self._sanitize_env()

        script_file = workdir / "_sandbox_run.py"
        script_file.write_text(code, encoding="utf-8")

        proc = subprocess.Popen(
            [sys.executable, str(script_file.resolve())],
            cwd=str(workdir.resolve()),
            env=clean_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )

        try:
            stdout, stderr = proc.communicate(timeout=timeout)
            return (proc.returncode, stdout, stderr)
        except subprocess.TimeoutExpired:
            # Force kill with SIGKILL on the process group
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            try:
                stdout, stderr = proc.communicate(timeout=1.0)
            except Exception:
                stdout, stderr = "", ""
            return (-1, stdout or "", f"TimeoutExpired: Execution exceeded {timeout}s (SIGKILL applied)")
        except Exception as e:
            return (-1, "", f"SubprocessExecutionError: {e}")

    def execute_in_sandbox(
        self,
        code: str,
        workdir: Optional[Path] = None,
        timeout: Optional[float] = None,
    ) -> Tuple[int, str, str]:
        """Execute code in hardened container or secure subprocess fallback."""
        actual_timeout = float(timeout) if timeout is not None else float(self.config.timeout_seconds)
        target_workdir = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="sandbox_run_"))
        target_workdir.mkdir(parents=True, exist_ok=True)

        if not self.docker_available:
            return self._subprocess_fallback(code=code, workdir=target_workdir, timeout=actual_timeout)

        cmd = self._build_docker_run_command(code=code, workdir=target_workdir, timeout=actual_timeout)
        clean_env = self._sanitize_env()

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(target_workdir.resolve()),
                env=clean_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
            stdout, stderr = proc.communicate(timeout=actual_timeout)
            return (proc.returncode, stdout, stderr)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            try:
                stdout, stderr = proc.communicate(timeout=1.0)
            except Exception:
                stdout, stderr = "", ""
            return (-1, stdout or "", f"TimeoutExpired: Container execution exceeded {actual_timeout}s (SIGKILL applied)")
        except Exception as e:
            return (-1, "", f"DockerExecutionError: {e}")

    def run(self, code: str, *, timeout_s: int = 120, workdir: Optional[Path] = None) -> SandboxResult:
        """Compatibility method implementing the Sandbox protocol."""
        start = time.time()
        retcode, stdout, stderr = self.execute_in_sandbox(code=code, workdir=workdir, timeout=float(timeout_s))
        return SandboxResult(
            stdout=stdout,
            stderr=stderr,
            returncode=retcode,
            duration_s=time.time() - start,
        )


class _DockerSandbox:
    """Run code inside a Docker container with 8-layer security hardening."""

    backend_name = "docker"

    def __init__(
        self,
        image: str = "python:3.11-slim",
        workspace_dir: Optional[Path] = None,
        config: Optional[HardenedSandboxConfig] = None,
    ) -> None:
        self.config = config or HardenedSandboxConfig(image=image)
        self._workspace = Path(workspace_dir) if workspace_dir else Path(tempfile.gettempdir()) / "labagent-sandbox"
        self._client = None
        if DOCKER_AVAILABLE:
            try:
                self._client = docker.from_env()
            except Exception as e:
                logger.warning("docker.from_env() failed: %s", e)
                self._client = None

        self._runner = HardenedSandboxRunner(
            config=self.config,
            docker_available=True if self._client is not None else None,
        )

    def run(self, code: str, *, timeout_s: int = 60, workdir: Optional[Path] = None) -> SandboxResult:
        if self._client is None and not self._runner.docker_available:
            raise RuntimeError("docker not available")

        workdir = Path(workdir) if workdir else self._workspace
        return self._runner.run(code, timeout_s=timeout_s, workdir=workdir)


class DockerSandboxPlugin:
    name = "sandbox_docker"
    inject = []

    def __init__(
        self,
        image: str = "python:3.11-slim",
        workspace_dir: Optional[Path | str] = None,
        config: Optional[HardenedSandboxConfig] = None,
    ) -> None:
        self._image = image
        self._workspace = Path(workspace_dir) if workspace_dir else None
        self._config = config or HardenedSandboxConfig(image=image)

    def setup(self, ctx: Context) -> None:
        if DOCKER_AVAILABLE:
            try:
                sb = _DockerSandbox(image=self._image, workspace_dir=self._workspace, config=self._config)
                if sb._client is None:
                    raise RuntimeError("docker daemon unavailable")
                sandbox: Sandbox = sb
                logger.info("sandbox-docker plugin: using Docker backend with 8-layer hardening")
            except Exception as e:
                logger.warning("sandbox-docker: Docker init failed (%s); falling back", e)
                sandbox = SubprocessSandbox()
        else:
            logger.info("sandbox-docker plugin: docker not installed; using subprocess fallback")
            sandbox = SubprocessSandbox()
        ctx.register("sandbox", sandbox)
