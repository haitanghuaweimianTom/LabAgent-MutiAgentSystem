"""CodeRetryPlugin - emit retry requests for truncated code runs.

Subscribes to `experiment/incomplete`. Tracks attempt count per run_id
and emits `code/retry` events (with attempt number) for downstream
consumers (e.g. a wrapper that re-calls the LLM with "continue from
where you left off" prompt).

This is the request-emitter half of the self-heal pattern. The actual
LLM re-call lives in the CLI loop (or a future orchestration plugin).
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from labagent.plugin import Context

logger = logging.getLogger(__name__)


class CodeRetryPlugin:
    name = "code_retry"
    inject = []

    def __init__(self, max_retries: int = 2) -> None:
        self._max = max_retries
        self._attempts: dict[str, int] = {}
        self._ctx: Optional[Context] = None

    def setup(self, ctx: Context) -> None:
        self._ctx = ctx
        ctx.on("experiment/incomplete", lambda p: self._on_incomplete(p))
        logger.info("code-retry plugin: ready (max_retries=%d)", self._max)

    def _on_incomplete(self, payload: dict[str, Any]) -> None:
        run_id = payload.get("run_id", "run")
        n = self._attempts.get(run_id, 0) + 1
        if n > self._max:
            logger.warning(
                "code-retry: run %s exhausted %d retries, giving up",
                run_id, self._max,
            )
            return
        self._attempts[run_id] = n
        ev = {
            "run_id": run_id,
            "attempt": n,
            "max_retries": self._max,
            "reason": payload.get("reason", "unknown"),
            "stdout_preview": payload.get("stdout_preview", ""),
        }
        if self._ctx is not None:
            self._ctx.emit("code/retry", ev)
        logger.info("code-retry: requested retry for %s (attempt %d/%d)",
                    run_id, n, self._max)
