"""Tests for labagent_experiment_runner plugin."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin import Context


def test_runs_python_code_in_sandbox():
    from labagent_experiment_runner.plugin import ExperimentRunnerPlugin
    from labagent.plugin.context import Context
    captured = []
    ctx = Context()
    p = ExperimentRunnerPlugin(timeout_s=10)
    p.setup(ctx)
    ctx.on("experiment/result", lambda r: captured.append(r))
    ctx.emit("step/end", {
        "step": "code",
        "run_id": "t",
        "result": {
            "output": "```python\nprint('hello world'); print(2+2)\n```",
        },
    })
    assert len(captured) == 1
    r = captured[0]
    assert r["step"] == "code"
    assert r["returncode"] == 0
    assert "hello world" in r["stdout"]
    assert "4" in r["stdout"]
    assert r["duration_s"] >= 0


def test_ignores_non_code_steps():
    from labagent.plugin.context import Context
    from labagent_experiment_runner.plugin import ExperimentRunnerPlugin
    captured = []
    ctx = Context()
    p = ExperimentRunnerPlugin()
    p.setup(ctx)
    ctx.on("experiment/result", lambda r: captured.append(r))
    ctx.emit("step/end", {"step": "research", "result": {"output": "no code"}})
    assert captured == []  # research step shouldn't trigger code execution


def test_handles_bad_code_gracefully():
    from labagent.plugin.context import Context
    from labagent_experiment_runner.plugin import ExperimentRunnerPlugin
    captured = []
    ctx = Context()
    p = ExperimentRunnerPlugin(timeout_s=5)
    p.setup(ctx)
    ctx.on("experiment/result", lambda r: captured.append(r))
    ctx.emit("step/end", {
        "step": "code",
        "result": {"output": "```python\nimport sys; sys.exit(1)\n```"},
    })
    assert len(captured) == 1
    assert captured[0]["returncode"] != 0


def test_handles_timeout():
    from labagent.plugin.context import Context
    from labagent_experiment_runner.plugin import ExperimentRunnerPlugin
    captured = []
    ctx = Context()
    p = ExperimentRunnerPlugin(timeout_s=1)
    p.setup(ctx)
    ctx.on("experiment/result", lambda r: captured.append(r))
    ctx.emit("step/end", {
        "step": "code",
        "result": {"output": "```python\nimport time; time.sleep(10)\n```"},
    })
    assert len(captured) == 1
    assert "timeout" in (captured[0].get("stderr") or "").lower() or captured[0]["returncode"] != 0
