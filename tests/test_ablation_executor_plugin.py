"""Tests for labagent_ablation_executor plugin."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin import Context

MOCK_LLM = lambda sys, user, **kw: {
    "choices": [{"message": {
        "content": "```python\nimport random\nrandom.seed(0)\nprint(f'metric_a: {random.random():.4f}')\n```"
    }}]
}


def test_ablation_executor_generates_and_runs(tmp_path):
    from labagent_ablation_executor import AblationExecutorPlugin
    captured = []
    ctx = Context()
    p = AblationExecutorPlugin(llm_call=MOCK_LLM, timeout_s=10, out_dir=tmp_path)
    p.setup(ctx)
    ctx.on("experiment/result", lambda r: captured.append(r))
    # Emit ablation proposals with original code
    ctx.emit("ablation/proposals", {
        "run_id": "test1",
        "baseline_output": "```python\nimport random\nrandom.seed(0)\nprint(f'metric_a: {random.random():.4f}')\n```",
        "proposals": [
            {"name": "no_seed", "modification": "Remove the random.seed(0) call"},
        ],
    })
    assert len(captured) == 1
    assert captured[0]["ablation_name"] == "no_seed"
    # Should have run and produced output
    assert captured[0]["returncode"] == 0
    assert "metric_a" in captured[0]["stdout"]


def test_ablation_executor_skips_empty_proposals():
    from labagent_ablation_executor import AblationExecutorPlugin
    captured = []
    ctx = Context()
    p = AblationExecutorPlugin(llm_call=MOCK_LLM)
    p.setup(ctx)
    ctx.on("experiment/result", lambda r: captured.append(r))
    ctx.emit("ablation/proposals", {
        "run_id": "test2",
        "baseline_output": "some text",
        "proposals": [],
    })
    assert len(captured) == 0


def test_ablation_executor_persists_to_json(tmp_path):
    from labagent_ablation_executor import AblationExecutorPlugin
    ctx = Context()
    p = AblationExecutorPlugin(llm_call=MOCK_LLM, out_dir=tmp_path)
    p.setup(ctx)
    ctx.emit("ablation/proposals", {
        "run_id": "test3",
        "baseline_output": "```python\nprint('hello')\n```",
        "proposals": [
            {"name": "simplified", "modification": "Simplify the code"},
        ],
    })
    files = list(tmp_path.glob("test3-simplified.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text())
    assert data["ablation_name"] == "simplified"


def test_ablation_executor_multiple_proposals(tmp_path):
    from labagent_ablation_executor import AblationExecutorPlugin
    captured = []
    ctx = Context()
    p = AblationExecutorPlugin(llm_call=MOCK_LLM, out_dir=tmp_path)
    p.setup(ctx)
    ctx.on("experiment/result", lambda r: captured.append(r))
    ctx.emit("ablation/proposals", {
        "run_id": "test4",
        "baseline_output": "```python\nprint('x')\n```",
        "proposals": [
            {"name": "ab1", "modification": "mod1"},
            {"name": "ab2", "modification": "mod2"},
        ],
    })
    assert len(captured) == 2
    assert captured[0]["ablation_name"] == "ab1"
    assert captured[1]["ablation_name"] == "ab2"
