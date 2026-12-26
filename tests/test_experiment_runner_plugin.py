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


def test_isolated_work_dir_and_cwd(tmp_path):
    from labagent.plugin.context import Context
    from labagent_experiment_runner.plugin import ExperimentRunnerPlugin
    captured = []
    ctx = Context()
    p = ExperimentRunnerPlugin(timeout_s=5)
    p.setup(ctx)
    ctx.on("experiment/result", lambda r: captured.append(r))

    custom_dir = tmp_path / "sandbox_evidence"
    code = (
        "import os\n"
        "with open('artifact.txt', 'w') as f:\n"
        "    f.write('created_in_sandbox')\n"
        "print('CWD:', os.getcwd())\n"
    )
    ctx.emit("step/end", {
        "step": "code",
        "run_id": "test_cwd",
        "work_dir": str(custom_dir),
        "result": {"output": f"```python\n{code}\n```"},
    })
    assert len(captured) == 1
    res = captured[0]
    assert res["returncode"] == 0
    assert str(custom_dir) in res["stdout"]
    assert (custom_dir / "artifact.txt").exists()
    assert (custom_dir / "artifact.txt").read_text() == "created_in_sandbox"


def test_sensitive_env_keys_stripped(tmp_path, monkeypatch):
    from labagent.plugin.context import Context
    from labagent_experiment_runner.plugin import ExperimentRunnerPlugin
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-test-key")
    monkeypatch.setenv("DATABASE_PASSWORD", "super_secret_password")
    monkeypatch.setenv("NORMAL_PARAM", "safe_value")

    captured = []
    ctx = Context()
    p = ExperimentRunnerPlugin(timeout_s=5)
    p.setup(ctx)
    ctx.on("experiment/result", lambda r: captured.append(r))

    code = (
        "import os\n"
        "has_key = 'OPENAI_API_KEY' in os.environ\n"
        "has_pwd = 'DATABASE_PASSWORD' in os.environ\n"
        "has_normal = 'NORMAL_PARAM' in os.environ\n"
        "print(f'has_key:{has_key}, has_pwd:{has_pwd}, has_normal:{has_normal}')\n"
    )
    ctx.emit("step/end", {
        "step": "code",
        "run_id": "test_sec",
        "work_dir": str(tmp_path),
        "result": {"output": f"```python\n{code}\n```"},
    })
    assert len(captured) == 1
    out = captured[0]["stdout"]
    assert "has_key:False" in out
    assert "has_pwd:False" in out
    assert "has_normal:True" in out

