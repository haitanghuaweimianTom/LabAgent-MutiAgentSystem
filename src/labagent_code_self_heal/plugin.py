"""CodeSelfHealPlugin - detect and warn about incomplete experiment runs.

Subscribes to `experiment/result`. When a run returns rc=0 but stdout
is empty (e.g. the LLM-generated code was truncated before any print
statement), emits `experiment/incomplete` so downstream plugins (or the
user) know that no real data was produced.

The plugin does NOT retry the LLM itself — that's the role of a
sibling "self-fix" plugin. This one is purely the diagnostic layer.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

from labagent.plugin import Context

logger = logging.getLogger(__name__)

# Heuristic: if stdout has at least one `name: number` line, treat as
# having data; otherwise it's empty for our purposes.
_METRIC_LINE_RE = re.compile(r"^\s*[A-Za-z_][A-Za-z0-9_\-\.]*\s*[:=]\s*-?\d", re.MULTILINE)


def _has_metrics(stdout: str) -> bool:
    if not stdout:
        return False
    return bool(_METRIC_LINE_RE.search(stdout))


class CodeSelfHealPlugin:
    name = "code_self_heal"
    inject = []

    def __init__(self) -> None:
        self._ctx: Optional[Context] = None

    def setup(self, ctx: Context) -> None:
        self._ctx = ctx
        ctx.on("experiment/result", lambda p: self._on_experiment(p))
        logger.info("code-self-heal plugin: ready (diagnostic only)")

    def _on_experiment(self, payload: dict[str, Any]) -> None:
        run_id = payload.get("run_id", "run")
        returncode = payload.get("returncode", 0)
        stdout = payload.get("stdout", "") or ""
        stderr = payload.get("stderr", "") or ""

        # Case 1: code failed (non-zero return code)
        if returncode != 0:
            reason = "code_error"
            # Extract the last traceback line for easier debugging
            tb = ""
            for line in stderr.splitlines()[::-1]:
                if line.strip().startswith("^"):
                    continue
                if "Error" in line or "Exception" in line:
                    tb = line.strip()
                    break
            ev = {
                "run_id": run_id,
                "reason": reason,
                "returncode": returncode,
                "stderr_tail": stderr[-800:],
                "traceback_line": tb,
            }
            logger.warning(
                "code-self-heal: run %s failed (rc=%d): %s",
                run_id, returncode, tb or stderr[-200:],
            )
            if self._ctx is not None:
                self._ctx.emit("experiment/incomplete", ev)
            return

        # Case 2: rc=0 but no metric data
        if _has_metrics(stdout):
            return
        reason = "empty_stdout" if not stdout.strip() else "no_metric_lines"
        logger.warning(
            "code-self-heal: run %s produced no metric data (reason=%s, stdout_len=%d)",
            run_id, reason, len(stdout),
        )
        ev = {
            "run_id": run_id,
            "reason": reason,
            "stdout_len": len(stdout),
            "stdout_preview": stdout[:200],
        }
        if self._ctx is not None:
            self._ctx.emit("experiment/incomplete", ev)
