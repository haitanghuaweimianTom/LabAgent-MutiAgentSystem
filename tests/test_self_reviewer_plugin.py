"""Tests for labagent_self_reviewer plugin."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin import Context


def test_self_reviewer_emits_review_on_session_end(tmp_path):
    from labagent.plugin.context import Context
    from labagent_self_reviewer.plugin import SelfReviewerPlugin
    captured = []
    ctx = Context()
    review_json = json.dumps({
        "scores": {"novelty": 3, "soundness": 4, "clarity": 4, "significance": 3},
        "recommendation": "revise",
        "major_issues": ["limited novelty"],
        "minor_issues": ["typos"],
        "summary": "Solid work but needs more novel contribution.",
    })
    p = SelfReviewerPlugin(out_dir=tmp_path, llm_call=lambda s, u, **kw: {
        "choices": [{"message": {"content": review_json}}],
        "usage": {"total_tokens": 0},
    })
    p.setup(ctx)
    ctx.on("review/result", lambda r: captured.append(r))
    ctx.emit("session/end", {"run_id": "r1", "paper_md": "# My Paper\n\nSome content here."})
    assert len(captured) == 1
    rev = captured[0]
    assert rev["scores"]["novelty"] == 3
    assert rev["recommendation"] == "revise"
    assert "summary" in rev
    files = list((tmp_path).glob("*-review.json"))
    assert files, "review file not written"


def test_self_reviewer_handles_llm_failure():
    from labagent.plugin.context import Context
    from labagent_self_reviewer.plugin import SelfReviewerPlugin
    captured = []
    ctx = Context()
    def bad_call(s, u, **kw):
        raise RuntimeError("LLM down")
    p = SelfReviewerPlugin(llm_call=bad_call)
    p.setup(ctx)
    ctx.on("review/result", lambda r: captured.append(r))
    ctx.emit("session/end", {"run_id": "r2", "paper_md": "# paper"})
    assert len(captured) == 1
    assert "error" in captured[0]


def test_self_reviewer_prompt_contains_paper_text():
    """The LLM prompt must include the paper content for review."""
    from labagent_self_reviewer.plugin import SelfReviewerPlugin
    captured_prompts = []
    def capture(s, u, **kw):
        captured_prompts.append((s, u))
        return {
            "choices": [{"message": {"content": json.dumps({
                "scores": {}, "recommendation": "reject", "summary": "x"
            })}}],
        }
    p = SelfReviewerPlugin(llm_call=capture)
    paper = "# Title\n\nAbstract: doing VRP for bike sharing."
    p.review_paper(paper, run_id="r3")
    assert any("VRP" in u and "bike sharing" in u for _, u in captured_prompts)
