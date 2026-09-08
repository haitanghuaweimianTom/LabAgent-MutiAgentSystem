"""Tests for labagent_self_refine plugin."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin import Context

MOCK_LLM = lambda sys, user, **kw: {"choices": [{"message": {"content": "mock response"}}]}


def test_self_refine_triggers_on_low_scores(tmp_path):
    from labagent_self_refine import SelfRefinePlugin
    captured = []
    ctx = Context()
    p = SelfRefinePlugin(llm_call=MOCK_LLM, threshold=3, max_iterations=2, out_dir=tmp_path)
    p.setup(ctx)
    ctx.on("pipeline/refine", lambda r: captured.append(r))
    # Emit session/end with low scores
    ctx.emit("session/end", {
        "run_id": "test1",
        "review": {
            "scores": {"novelty": 1, "soundness": 1, "clarity": 2, "significance": 1},
            "major_issues": ["No baselines", "Code truncated"],
            "minor_issues": ["Writing unclear"],
        },
    })
    assert len(captured) == 1
    assert captured[0]["iteration"] == 1
    assert captured[0]["avg_score"] == 1.25
    assert "No baselines" in captured[0]["code_refine_system"]


def test_self_refine_skips_high_scores(tmp_path):
    from labagent_self_refine import SelfRefinePlugin
    captured = []
    ctx = Context()
    p = SelfRefinePlugin(llm_call=MOCK_LLM, threshold=3, out_dir=tmp_path)
    p.setup(ctx)
    ctx.on("pipeline/refine", lambda r: captured.append(r))
    ctx.emit("session/end", {
        "run_id": "test2",
        "review": {
            "scores": {"novelty": 4, "soundness": 3, "clarity": 4, "significance": 3},
            "major_issues": [],
            "minor_issues": [],
        },
    })
    assert len(captured) == 0


def test_self_refine_respects_max_iterations(tmp_path):
    from labagent_self_refine import SelfRefinePlugin
    captured = []
    ctx = Context()
    p = SelfRefinePlugin(llm_call=MOCK_LLM, threshold=3, max_iterations=1, out_dir=tmp_path)
    p.setup(ctx)
    ctx.on("pipeline/refine", lambda r: captured.append(r))
    # First iteration
    ctx.emit("session/end", {
        "run_id": "test3",
        "review": {"scores": {"novelty": 1}, "major_issues": ["x"]},
    })
    assert len(captured) == 1
    # Second iteration should be blocked
    ctx.emit("session/end", {
        "run_id": "test3",
        "review": {"scores": {"novelty": 1}, "major_issues": ["x"]},
    })
    assert len(captured) == 1  # Still 1


def test_self_refine_handles_no_review():
    from labagent_self_refine import SelfRefinePlugin
    captured = []
    ctx = Context()
    p = SelfRefinePlugin(llm_call=MOCK_LLM, threshold=3)
    p.setup(ctx)
    ctx.on("pipeline/refine", lambda r: captured.append(r))
    ctx.emit("session/end", {"run_id": "test4", "review": None})
    assert len(captured) == 0


def test_self_refine_persists_to_json(tmp_path):
    from labagent_self_refine import SelfRefinePlugin
    ctx = Context()
    p = SelfRefinePlugin(llm_call=MOCK_LLM, threshold=3, out_dir=tmp_path)
    p.setup(ctx)
    ctx.emit("session/end", {
        "run_id": "test5",
        "review": {
            "scores": {"novelty": 1, "soundness": 1},
            "major_issues": ["issue1"],
        },
    })
    files = list(tmp_path.glob("refine_*.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text())
    assert data["iteration"] == 1
    assert "issue1" in data["code_refine_system"]
