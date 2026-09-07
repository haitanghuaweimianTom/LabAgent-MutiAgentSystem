"""ExperimentRunnerPlugin - actually executes generated code in a subprocess.

Subscribes to `step/end` for the "code" step, runs the extracted code, and
emits `experiment/result` with stdout/stderr/returncode/duration.

This is the "evidence" layer: SakanaAI v2's design says the paper's claims
must be backed by real experiment outputs, not just plausible prose.
"""

from __future__ import annotations

import logging
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

from labagent.plugin import Context

logger = logging.getLogger(__name__)

_CODE_BLOCK_RE = re.compile(r"```(?:python|py)?\n(.*?)```", re.DOTALL)


def _extract_code(text: str) -> Optional[str]:
    """Pull the first Python code block from text."""
    m = _CODE_BLOCK_RE.search(text or "")
    if m:
        return m.group(1)
    return None


class ExperimentRunnerPlugin:
    name = "experiment_runner"
    inject = []

    def __init__(self, timeout_s: int = 60, python_bin: str = None) -> None:
        self._timeout_s = timeout_s
        self._python = python_bin or sys.executable
        self._ctx: Optional[Context] = None

    def setup(self, ctx: Context) -> None:
        self._ctx = ctx
        ctx.on("step/end", lambda p: self._on_step_end(p))
        logger.info("experiment-runner plugin: ready (timeout=%ds)", self._timeout_s)

    def _on_step_end(self, payload: dict[str, Any]) -> None:
        if payload.get("step") != "code":
            return
        result = payload.get("result") or {}
        text = (result.get("output") or "") + "\n" + (
            (result.get("processed") or {}).get("code") or ""
        )
        code = _extract_code(text)
        if not code:
            logger.warning("experiment-runner: no code block found in step/end payload")
            return
        run_id = payload.get("run_id", "run")
        ev = self._run_code(code, run_id=run_id)
        ev["step"] = "code"
        ev["run_id"] = run_id
        if self._ctx is not None:
            self._ctx.emit("experiment/result", ev)
        else:
            logger.info("experiment-runner result: rc=%d stdout=%r", ev["returncode"], ev["stdout"][:200])

    def _run_code(self, code: str, *, run_id: str) -> dict[str, Any]:
        t0 = time.time()
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, prefix=f"exp_{run_id}_"
        ) as f:
            f.write(code)
            script_path = f.name
        try:
            proc = subprocess.run(
                [self._python, script_path],
                capture_output=True, text=True, timeout=self._timeout_s,
            )
            return {
                "stdout": proc.stdout or "",
                "stderr": proc.stderr or "",
                "returncode": proc.returncode,
                "duration_s": round(time.time() - t0, 4),
                "script_path": script_path,
            }
        except subprocess.TimeoutExpired as e:
            return {
                "stdout": e.stdout.decode("utf-8", "replace") if e.stdout else "",
                "stderr": f"timeout after {self._timeout_s}s",
                "returncode": -1,
                "duration_s": round(time.time() - t0, 4),
                "script_path": script_path,
            }
        except Exception as e:
            return {
                "stdout": "",
                "stderr": f"runner error: {e}",
                "returncode": -2,
                "duration_s": round(time.time() - t0, 4),
                "script_path": script_path,
            }
