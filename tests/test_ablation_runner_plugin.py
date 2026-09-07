"""Tests for labagent_ablation_runner plugin."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin import Context


def test_ablation_emits_proposals_on_experiment_result(tmp_path):
    from labagent.plugin.context import Context
    from labagent_ablation_runner.plugin import AblationRunnerPlugin
    captured = []
    ctx = Context()
    # Mock: ask for ablations => return a list
    proposals_json = json.dumps([
        {"name": "no_optimizer", "modification": "Remove the optimizer"},
        {"name": "no_heuristic", "modification": "Replace heuristic with random"},
    ])
    p = AblationRunnerPlugin(out_dir=tmp_path, llm_call=lambda s, u, **kw: {
        "choices": [{"message": {"content": proposals_json}}],
    })
    p.setup(ctx)
    ctx.on("ablation/proposals", lambda r: captured.append(r))
    ctx.emit("experiment/result", {
        "step": "code",
        "run_id": "r1",
        "returncode": 0,
        "stdout": "metric: 0.95",
    })
    assert len(captured) == 1
    assert len(captured[0]["proposals"]) == 2
    assert captured[0]["proposals"][0]["name"] == "no_optimizer"


def test_ablation_ignores_failed_runs():
    from labagent.plugin.context import Context
    from labagent_ablation_runner.plugin import AblationRunnerPlugin
    captured = []
    ctx = Context()
    p = AblationRunnerPlugin(llm_call=lambda s, u, **kw: {
        "choices": [{"message": {"content": "[]"}}],
    })
    p.setup(ctx)
    ctx.on("ablation/proposals", lambda r: captured.append(r))
    ctx.emit("experiment/result", {"returncode": 1, "step": "code", "run_id": "r1"})
    assert captured == []


def test_ablation_prompt_focuses_on_components():
    """The LLM should be asked to suggest component ablations."""
    from labagent_ablation_runner.plugin import AblationRunnerPlugin
    captured_prompts = []
    def capture(s, u, **kw):
        captured_prompts.append(u)
        return {"choices": [{"message": {"content": "[]"}}]}
    p = AblationRunnerPlugin(llm_call=capture)
    p._propose_ablation("code that uses MILP+ALNS+heuristic", "metric: 0.9")
    assert any("MILP" in u and "ablation" in u.lower() for u in captured_prompts)
