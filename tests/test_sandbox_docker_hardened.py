"""Comprehensive test suite for the hardened Docker sandbox module with 8-layer security defense."""

import json
import os
import shutil
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent_sandbox_docker.plugin import (
    DockerSandboxPlugin,
    HardenedSandboxConfig,
    HardenedSandboxRunner,
)
from labagent_sandbox_docker.sandbox_protocol import SandboxResult


def test_hardened_sandbox_config_defaults():
    """Verify that default HardenedSandboxConfig strictly fulfills the 8-layer specifications."""
    config = HardenedSandboxConfig()

    # 1. Identity & Environment: Rootless/non-root user (uid 10001)
    assert config.user_uid == 10001

    # 2. Network Isolation: none
    assert config.network_mode == "none"

    # 3. Hardware quotas: CPU limit 2.0, memory 4g, disk 512MB
    assert config.cpu_limit == "2.0"
    assert config.memory_limit == "4g"
    assert config.disk_quota_mb == 512

    # 4. Process proliferation control: pids limit 64
    assert config.pids_limit == 64

    # 5. Timeout: 120.0s
    assert config.timeout_seconds == 120.0

    # 6. Filesystem mounts: readonly system mounts and writable workdir
    assert "/usr" in config.readonly_mounts
    assert "/lib" in config.readonly_mounts
    assert "/etc" in config.readonly_mounts
    assert config.writable_workdir == "/tmp/sandbox_work"

    # 7. Strip env vars: at least the 8 critical keys
    expected_stripped = [
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_ACCESS_KEY_ID",
        "DATABASE_URL",
        "REDIS_URL",
    ]
    for key in expected_stripped:
        assert key in config.strip_env_vars

    # 8. Seccomp profile default is None
    assert config.seccomp_profile is None


def test_docker_run_command_args_eight_layers(tmp_path):
    """Test that build_container_args emits command line args containing all eight security layers."""
    runner = HardenedSandboxRunner(docker_available=True)
    code = "print('secure code')"
    timeout = 45.0
    args = runner.build_container_args(code=code, workdir=tmp_path, timeout=timeout)

    assert "run" in args
    assert "--rm" in args

    # 1. Identity & Non-root uid
    assert "--user" in args
    user_idx = args.index("--user")
    assert args[user_idx + 1] == "10001:10001"
    assert "--cap-drop=ALL" in args
    assert "--security-opt=no-new-privileges:true" in args

    # 2. Network none
    assert "--network" in args
    net_idx = args.index("--network")
    assert args[net_idx + 1] == "none"

    # 3. Hardware quotas: memory and CPU
    assert "--memory" in args
    mem_idx = args.index("--memory")
    assert args[mem_idx + 1] == "4g"

    assert "--cpus" in args
    cpu_idx = args.index("--cpus")
    assert args[cpu_idx + 1] == "2.0"

    # 4. Process proliferation: pids-limit
    assert "--pids-limit" in args
    pids_idx = args.index("--pids-limit")
    assert args[pids_idx + 1] == "64"

    # 5. Filesystem protection: readonly rootfs + writable workdir (host
    # bind-mounts of /usr,/lib,/etc are intentionally omitted because the
    # container image already provides those directories read-only under
    # --read-only; binding host dirs would override the container FS and
    # break execution).
    assert "--read-only" in args
    assert f"-v" in args
    assert f"{tmp_path.resolve()}:/tmp/sandbox_work:rw" in args
    assert "-w" in args
    w_idx = args.index("-w")
    assert args[w_idx + 1] == "/tmp/sandbox_work"
    # tmpfs with disk quota
    assert any("--tmpfs" == a or a.startswith("/tmp:rw") for a in args)

    # 6. Syscall filtering & privilege escalation prevention
    # no-new-privileges is always set (may be combined with = syntax)
    assert any(a == "--security-opt" or a.startswith("--security-opt") for a in args)
    seccomp_configured = runner.config.seccomp_profile is not None
    if seccomp_configured:
        assert any("seccomp=" in a for a in args)

    # 7. Timeout circuit breaker: stop-timeout
    assert "--stop-timeout" in args
    stop_idx = args.index("--stop-timeout")
    assert args[stop_idx + 1] == "45"

    # 8. Python command & code
    assert args[-3:] == ["python", "-c", code]


def test_custom_seccomp_profile_in_args(tmp_path):
    """Verify that a custom seccomp_profile path is passed to docker run."""
    custom_profile = "/etc/docker/custom_seccomp.json"
    config = HardenedSandboxConfig(seccomp_profile=custom_profile)
    runner = HardenedSandboxRunner(config=config, docker_available=True)

    args = runner.build_container_args("print(1)", tmp_path, 30.0)
    assert f"seccomp={custom_profile}" in args


def test_seccomp_profile_generation():
    """Verify that _build_seccomp_profile generates a valid minimal-privilege seccomp whitelist."""
    runner = HardenedSandboxRunner(docker_available=True)
    profile = runner._build_seccomp_profile()

    assert profile["defaultAction"] == "SCMP_ACT_ERRNO"
    assert "architectures" in profile
    assert len(profile["syscalls"]) > 0

    syscall_entry = profile["syscalls"][0]
    assert syscall_entry["action"] == "SCMP_ACT_ALLOW"
    allowed = syscall_entry["names"]

    # Verify essential syscalls are present
    for essential in ["read", "write", "openat", "close", "mmap", "exit_group"]:
        assert essential in allowed, f"Missing essential syscall: {essential}"

    # Verify dangerous syscalls are NOT in the whitelist
    for dangerous in ["reboot", "kexec_load", "init_module", "delete_module", "swapon", "swapoff"]:
        assert dangerous not in allowed, f"Dangerous syscall should not be allowed: {dangerous}"


def test_sanitize_env_strips_sensitive_keys():
    """Verify that _sanitize_env scrubs all sensitive variables and credentials."""
    runner = HardenedSandboxRunner()
    raw_env = {
        "OPENAI_API_KEY": "sk-openai-secret-123",
        "ANTHROPIC_API_KEY": "sk-ant-secret-456",
        "GEMINI_API_KEY": "ai-gemini-789",
        "GOOGLE_API_KEY": "ai-google-012",
        "AWS_SECRET_ACCESS_KEY": "aws-sec",
        "AWS_ACCESS_KEY_ID": "aws-id",
        "DATABASE_URL": "postgresql://root:pwd@localhost:5432/db",
        "REDIS_URL": "redis://:pass@localhost:6379",
        "USER_SECRET_TOKEN": "token_val",
        "DB_PASSWORD": "supersecretpassword",
        "SYSTEM_CREDENTIALS": "cred",
        "SAFE_VAR": "hello_world",
        "LANG": "en_US.UTF-8",
    }

    sanitized = runner._sanitize_env(raw_env)

    # Check that none of the sensitive keys leak
    for forbidden in [
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_ACCESS_KEY_ID",
        "DATABASE_URL",
        "REDIS_URL",
        "USER_SECRET_TOKEN",
        "DB_PASSWORD",
        "SYSTEM_CREDENTIALS",
    ]:
        assert forbidden not in sanitized

    # Check that safe variables remain
    assert sanitized.get("SAFE_VAR") == "hello_world"
    assert sanitized.get("LANG") == "en_US.UTF-8"


def test_subprocess_fallback_env_isolation(tmp_path, monkeypatch):
    """Verify that credentials in the host process environment do NOT leak into subprocess fallback."""
    monkeypatch.setenv("OPENAI_API_KEY", "leaked-openai-key-999")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "leaked-anthropic-key-888")
    monkeypatch.setenv("DATABASE_URL", "leaked-database-url")
    monkeypatch.setenv("SAFE_TEST_CONFIG", "safe_val")

    runner = HardenedSandboxRunner(docker_available=False)
    code = """
import os
print("OPENAI:", os.environ.get("OPENAI_API_KEY"))
print("ANTHROPIC:", os.environ.get("ANTHROPIC_API_KEY"))
print("DATABASE_URL:", os.environ.get("DATABASE_URL"))
print("SAFE:", os.environ.get("SAFE_TEST_CONFIG"))
"""
    exit_code, stdout, stderr = runner._subprocess_fallback(code, tmp_path, timeout=5.0)

    assert exit_code == 0
    assert "OPENAI: None" in stdout
    assert "ANTHROPIC: None" in stdout
    assert "DATABASE_URL: None" in stdout
    assert "SAFE: safe_val" in stdout


def test_subprocess_fallback_cwd_restriction(tmp_path):
    """Verify that subprocess fallback strictly constrains the execution working directory."""
    runner = HardenedSandboxRunner(docker_available=False)
    code = "import os; print('CWD:' + os.getcwd())"

    exit_code, stdout, stderr = runner._subprocess_fallback(code, tmp_path, timeout=5.0)

    assert exit_code == 0
    expected_cwd = f"CWD:{str(tmp_path.resolve())}"
    assert expected_cwd in stdout.strip()


def test_subprocess_fallback_timeout_sigkill(tmp_path):
    """Verify that execution timeout triggers SIGKILL circuit-breaker within tight timeframe."""
    runner = HardenedSandboxRunner(docker_available=False)
    code = "import time; time.sleep(10)"

    import time
    start = time.time()
    exit_code, stdout, stderr = runner._subprocess_fallback(code, tmp_path, timeout=0.3)
    elapsed = time.time() - start

    assert exit_code == -1
    assert "TimeoutExpired" in stderr
    assert "SIGKILL" in stderr
    # Should terminate rapidly without hanging for the full 10 seconds
    assert elapsed < 2.0


def test_subprocess_fallback_normal_execution(tmp_path):
    """Verify that standard Python code executes and returns expected stdout/stderr."""
    runner = HardenedSandboxRunner(docker_available=False)
    code = """
def compute():
    return 12 * 7

print(f"Computed={compute()}")
"""
    exit_code, stdout, stderr = runner._subprocess_fallback(code, tmp_path, timeout=5.0)

    assert exit_code == 0
    assert "Computed=84" in stdout
    assert stderr == ""


def test_subprocess_fallback_syntax_error(tmp_path):
    """Verify that runtime or syntax errors in sandbox are captured with non-zero exit code."""
    runner = HardenedSandboxRunner(docker_available=False)
    code = "def invalid syntax here"

    exit_code, stdout, stderr = runner._subprocess_fallback(code, tmp_path, timeout=5.0)

    assert exit_code != 0
    assert "SyntaxError" in stderr


def test_execute_in_sandbox_with_fallback(tmp_path):
    """Verify execute_in_sandbox routes to subprocess fallback when docker_available is False."""
    runner = HardenedSandboxRunner(docker_available=False)
    exit_code, stdout, stderr = runner.execute_in_sandbox("print('hello sandbox')", workdir=tmp_path)

    assert exit_code == 0
    assert stdout.strip() == "hello sandbox"
    assert stderr == ""


def test_execute_in_sandbox_docker_mocked(tmp_path, monkeypatch):
    """Verify execute_in_sandbox correctly invokes docker CLI when docker is marked available."""
    runner = HardenedSandboxRunner(docker_available=True)

    # Mock subprocess.Popen to simulate successful docker run
    mock_proc = MagicMock()
    mock_proc.returncode = 0
    mock_proc.communicate.return_value = ("docker container output\n", "")

    with patch("subprocess.Popen", return_value=mock_proc) as mock_popen:
        exit_code, stdout, stderr = runner.execute_in_sandbox("print('inside docker')", workdir=tmp_path)

        assert exit_code == 0
        assert stdout == "docker container output\n"
        assert mock_popen.called

        # Verify command arguments passed to Popen
        args, kwargs = mock_popen.call_args
        cmd_called = args[0]
        assert "run" in cmd_called
        assert "--read-only" in cmd_called
        assert "--network" in cmd_called
        assert kwargs["cwd"] == str(tmp_path.resolve())


def test_runner_run_method_protocol_compatibility(tmp_path):
    """Verify that HardenedSandboxRunner.run returns SandboxResult compatible with Sandbox Protocol."""
    runner = HardenedSandboxRunner(docker_available=False)
    result = runner.run("print('protocol-compliant')", timeout_s=5, workdir=tmp_path)

    assert isinstance(result, SandboxResult)
    assert result.success is True
    assert result.returncode == 0
    assert "protocol-compliant" in result.stdout
    assert result.duration_s >= 0.0
    assert isinstance(result.to_dict(), dict)


def test_plugin_integration_with_hardened_runner(tmp_path, monkeypatch):
    """Test DockerSandboxPlugin integration with context and fallback."""
    from labagent.plugin import Context

    # Simulate docker unavailable in plugin setup
    import labagent_sandbox_docker.plugin as mod
    monkeypatch.setattr(mod, "DOCKER_AVAILABLE", False)

    ctx = Context()
    plugin = DockerSandboxPlugin(workspace_dir=tmp_path)
    plugin.setup(ctx)

    sb = ctx.get("sandbox")
    assert sb is not None
    assert hasattr(sb, "run")
    assert sb.backend_name == "subprocess-fallback"

    res = sb.run("print('plugin ok')", workdir=tmp_path)
    assert res.success is True
    assert "plugin ok" in res.stdout
