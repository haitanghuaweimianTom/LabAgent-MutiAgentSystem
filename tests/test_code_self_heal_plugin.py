"""Tests for labagent_code_self_heal plugin."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin import Context


def test_healer_warns_on_empty_stdout():
    from labagent.plugin.context import Context
    from labagent_code_self_heal.plugin import CodeSelfHealPlugin
    captured = []
    ctx = Context()
    p = CodeSelfHealPlugin()
    p.setup(ctx)
    ctx.on("experiment/incomplete", lambda r: captured.append(r))
    # rc=0 but empty stdout -> incomplete
    ctx.emit("experiment/result", {
        "step": "code", "run_id": "r1",
        "returncode": 0, "stdout": "", "stderr": "",
    })
    assert len(captured) == 1
    assert captured[0]["reason"] == "empty_stdout"


def test_healer_emits_code_error_event_for_failed_runs():
    """Failed runs (non-zero returncode) now also emit incomplete (code_error)."""
    from labagent.plugin.context import Context
    from labagent_code_self_heal.plugin import CodeSelfHealPlugin
    captured = []
    ctx = Context()
    p = CodeSelfHealPlugin()
    p.setup(ctx)
    ctx.on("experiment/incomplete", lambda r: captured.append(r))
    ctx.emit("experiment/result", {
        "step": "code", "run_id": "r1", "returncode": 1, "stdout": "", "stderr": "boom"
    })
    assert len(captured) == 1
    assert captured[0]["reason"] == "code_error"


def test_healer_ignores_runs_with_metrics():
    from labagent.plugin.context import Context
    from labagent_code_self_heal.plugin import CodeSelfHealPlugin
    captured = []
    ctx = Context()
    p = CodeSelfHealPlugin()
    p.setup(ctx)
    ctx.on("experiment/incomplete", lambda r: captured.append(r))
    ctx.emit("experiment/result", {
        "step": "code", "run_id": "r1", "returncode": 0,
        "stdout": "total_cost: 100\navg_wait: 5\n",
    })
    assert captured == []


def test_healer_warns_on_code_error():
    """If code returns non-zero (syntax error, exception), also flag it."""
    from labagent.plugin.context import Context
    from labagent_code_self_heal.plugin import CodeSelfHealPlugin
    captured = []
    ctx = Context()
    p = CodeSelfHealPlugin()
    p.setup(ctx)
    ctx.on("experiment/incomplete", lambda r: captured.append(r))
    ctx.emit("experiment/result", {
        "step": "code", "run_id": "r1", "returncode": 1,
        "stderr": "SyntaxError: (' was never closed",
        "stdout": "",
    })
    assert len(captured) == 1
    assert captured[0]["reason"] == "code_error"
    assert captured[0]["returncode"] == 1
    assert "SyntaxError" in captured[0]["traceback_line"] or "SyntaxError" in captured[0]["stderr_tail"]
