"""Tests for labagent_code_retry plugin."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin import Context


def test_retry_emits_continue_request_on_incomplete():
    from labagent.plugin.context import Context
    from labagent_code_retry.plugin import CodeRetryPlugin
    captured = []
    ctx = Context()
    p = CodeRetryPlugin(max_retries=2)
    p.setup(ctx)
    ctx.on("code/retry", lambda r: captured.append(r))
    ctx.emit("experiment/incomplete", {
        "run_id": "r1", "reason": "empty_stdout", "stdout_len": 0,
    })
    assert len(captured) == 1
    assert captured[0]["run_id"] == "r1"
    assert captured[0]["attempt"] == 1


def test_retry_skips_when_attempts_exhausted():
    from labagent.plugin.context import Context
    from labagent_code_retry.plugin import CodeRetryPlugin
    captured = []
    ctx = Context()
    p = CodeRetryPlugin(max_retries=2)
    p.setup(ctx)
    ctx.on("code/retry", lambda r: captured.append(r))
    # Same run_id 3 times
    for _ in range(3):
        ctx.emit("experiment/incomplete", {"run_id": "r1", "reason": "x", "stdout_len": 0})
    # Only 2 retries should be emitted (max_retries=2)
    assert len(captured) == 2
    assert all(c["attempt"] <= 2 for c in captured)


def test_retry_handles_multiple_runs():
    from labagent.plugin.context import Context
    from labagent_code_retry.plugin import CodeRetryPlugin
    captured = []
    ctx = Context()
    p = CodeRetryPlugin(max_retries=2)
    p.setup(ctx)
    ctx.on("code/retry", lambda r: captured.append(r))
    ctx.emit("experiment/incomplete", {"run_id": "r1", "reason": "x", "stdout_len": 0})
    ctx.emit("experiment/incomplete", {"run_id": "r2", "reason": "x", "stdout_len": 0})
    assert len(captured) == 2
    assert {c["run_id"] for c in captured} == {"r1", "r2"}
