"""Sandbox protocol - abstracts the code-execution backend.

Two implementations in this repo:
  - default (subprocess): the existing `CodeSandbox` from sandbox_and_gates
  - DockerSandboxPlugin: uses Docker for isolation

Host code does `ctx.require("sandbox")` and gets whichever the active
plugin provides.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Protocol

try:
    from labagent.plugin import Context
except ImportError:
    Context = Any  # type: ignore[misc,assignment]

logger = logging.getLogger(__name__)


@dataclass
class SandboxResult:
    stdout: str
    stderr: str
    returncode: int
    duration_s: float

    @property
    def success(self) -> bool:
        return self.returncode == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "stdout": self.stdout,
            "stderr": self.stderr,
            "returncode": self.returncode,
            "duration_s": self.duration_s,
            "success": self.success,
        }


class Sandbox(Protocol):
    """Anything that can execute a Python file and return SandboxResult."""

    backend_name: str

    def run(self, code: str, *, timeout_s: int = 60, workdir: Optional[Path] = None) -> SandboxResult: ...


class SubprocessSandbox:
    """Default fallback: run the code in a subprocess with isolation."""

    backend_name = "subprocess-fallback"

    def __init__(self, sanitize_env: bool = True) -> None:
        self._sanitize = sanitize_env

    def run(self, code: str, *, timeout_s: int = 60, workdir: Optional[Path] = None) -> SandboxResult:
        import os
        import signal
        import sys
        import time

        workdir = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="sandbox-fb-"))
        workdir.mkdir(parents=True, exist_ok=True)
        script = workdir / "code.py"
        script.write_text(code, encoding="utf-8")
        start = time.time()

        env = dict(os.environ)
        if self._sanitize:
            strip_vars = {
                "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
                "AWS_SECRET_ACCESS_KEY", "AWS_ACCESS_KEY_ID", "DATABASE_URL", "REDIS_URL"
            }
            sensitive_sub = ("KEY", "SECRET", "TOKEN", "PASSWORD", "CREDENTIAL", "AUTH")
            env = {
                k: v for k, v in env.items()
                if k.upper() not in strip_vars and not any(sub in k.upper() for sub in sensitive_sub)
            }

        try:
            proc = subprocess.Popen(
                [sys.executable, str(script)],
                cwd=str(workdir.resolve()),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
            stdout, stderr = proc.communicate(timeout=timeout_s)
            return SandboxResult(
                stdout=stdout, stderr=stderr,
                returncode=proc.returncode,
                duration_s=time.time() - start,
            )
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            return SandboxResult(stdout="", stderr="timeout",
                                 returncode=-1, duration_s=time.time() - start)
