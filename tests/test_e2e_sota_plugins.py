"""End-to-end test: all 5 new SOTA plugins collaborate on a single session.

Simulates a full research session with a mock LLM. Verifies that:
1. parallel_research picks a direction at research step
2. code step generates a python block
3. experiment_runner actually runs it
4. ablation_runner proposes component ablations
5. session/end triggers self_reviewer AND latex_writer
6. paper.md → paper.tex pipeline works
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin import Context, PluginManager


def _make_mock_llm():
    """Mock LLM that returns canned responses for each call pattern."""
    call_count = [0]

    def llm(system, user, **kw):
        call_count[0] += 1
        s = system.lower()
        u = user.lower()
        # parallel_research proposer
        if "研究方向" in system or "3 个不同的高层研究方向" in system or "directions" in s:
            return {
                "choices": [{"message": {"content": json.dumps([
                    {"id": "D1", "title": "STGCN-RL hybrid", "approach": "Use STGCN for demand prediction + RL for rebalancing", "novelty": 4, "feasibility": 5, "impact": 4},
                    {"id": "D2", "title": "Pure MILP", "approach": "Mixed-integer linear programming only", "novelty": 2, "feasibility": 5, "impact": 2},
                ])}}]
            }
        # ablation proposer
        if "ablation" in s or "component" in s:
            return {
                "choices": [{"message": {"content": json.dumps([
                    {"name": "no_rl", "modification": "Replace RL with random policy", "expected_impact": "tests RL contribution"},
                ])}}]
            }
        # self-reviewer
        if "iclr" in s or "评审" in s or "reviewer" in s:
            return {
                "choices": [{"message": {"content": json.dumps({
                    "scores": {"novelty": 4, "soundness": 4, "clarity": 4, "significance": 4},
                    "recommendation": "weak accept",
                    "major_issues": ["could be more thorough"],
                    "minor_issues": ["typos"],
                    "summary": "Solid research pipeline with clear results.",
                })}}]
            }
        # code step
        if "```python" in user or "python" in u or "code" in s.lower():
            return {
                "choices": [{"message": {"content": "```python\n# simple VRP-like\nn = 5\nprint('stations:', n)\nprint('avg distance:', 1.5)\nprint('total cost:', 7.5)\n```"}}]
            }
        # modeling / writing default
        if "model" in u or "mathematical" in u:
            return {
                "choices": [{"message": {"content": "Mathematical model:\n- minimize: total_distance\n- subject to: each station served once"}}]
            }
        if "abstract" in u or "chinese" in u or "中文" in system:
            return {
                "choices": [{"message": {"content": "【研究问题】共享单车调度\n【方法】本文提出 XXX\n【主要结果】降低 12% 成本\n【意义】提升城市运营效率。\n\nKeywords: VRP, RL, scheduling"}}]
            }
        # default research
        if "research" in s or "literature" in u or "paper" in u:
            return {
                "choices": [{"message": {"content": "Recent work in bike-sharing rebalancing uses MILP, RL, and hybrid methods. Key papers: [1]..."}}]
            }
        # generic
        return {
            "choices": [{"message": {"content": "OK"}}]
        }
    return llm, call_count


def test_full_pipeline_with_all_5_plugins(tmp_path):
    from labagent_parallel_research.plugin import ParallelResearchPlugin
    from labagent_experiment_runner.plugin import ExperimentRunnerPlugin
    from labagent_ablation_runner.plugin import AblationRunnerPlugin
    from labagent_self_reviewer.plugin import SelfReviewerPlugin
    from labagent_latex_writer.plugin import LatexWriterPlugin

    llm, n_calls = _make_mock_llm()
    ctx = Context()
    ctx.register("llm_call", llm)

    # Wire all 5 plugins
    pr = ParallelResearchPlugin(out_dir=tmp_path / ".directions", n_directions=2)
    pr.setup(ctx)
    er = ExperimentRunnerPlugin(timeout_s=10)
    er.setup(ctx)
    ab = AblationRunnerPlugin(out_dir=tmp_path / ".ablations", max_proposals=1)
    ab.setup(ctx)
    sr = SelfReviewerPlugin(out_dir=tmp_path / ".reviews")
    sr.setup(ctx)
    lw = LatexWriterPlugin(out_dir=tmp_path / ".latex")
    lw.setup(ctx)

    # Capture all events
    events = []
    for ev in ["research/directions", "experiment/result", "ablation/proposals",
               "review/result", "paper/latex"]:
        ctx.on(ev, lambda r, e=ev: events.append((e, r)))

    run_id = "e2e-run"
    problem = "Bike sharing rebalancing in a city"

    # Simulate pipeline
    # Step 1: research
    ctx.emit("step/start", {"step": "research", "run_id": run_id, "problem": problem})
    ctx.emit("step/end", {
        "step": "research", "run_id": run_id,
        "result": {"output": "Recent work uses MILP, RL..."},
    })
    # Step 2: code
    code_output = "```python\nprint('OK')\n```"
    ctx.emit("step/start", {"step": "code", "run_id": run_id})
    ctx.emit("step/end", {
        "step": "code", "run_id": run_id,
        "result": {"output": code_output},
    })
    # Session end → triggers self-review + latex
    paper_md = (
        "# Bike Sharing Rebalancing\n\n"
        "## Abstract\n\nWe propose a hybrid MILP-RL approach.\n\n"
        "## 1. Introduction\n\nBike sharing is important for cities."
    )
    ctx.emit("session/end", {"run_id": run_id, "paper_md": paper_md})

    # Verify all 5 events fired
    ev_types = {e[0] for e in events}
    assert "research/directions" in ev_types
    assert "experiment/result" in ev_types
    assert "ablation/proposals" in ev_types
    assert "review/result" in ev_types
    assert "paper/latex" in ev_types, f"missing paper/latex; got: {ev_types}"

    # Verify artifact files
    directions_file = next((tmp_path / ".directions").glob("*-directions.json"), None)
    assert directions_file, "directions file not written"
    review_file = next((tmp_path / ".reviews").glob("*-review.json"), None)
    assert review_file, "review file not written"
    ablation_file = next((tmp_path / ".ablations").glob("*-ablation.json"), None)
    assert ablation_file, "ablation file not written"
    tex_file = next((tmp_path / ".latex").glob("*.tex"), None)
    assert tex_file, "tex file not written"
    assert "\\documentclass" in tex_file.read_text(encoding="utf-8")
    # Experiment was run
    exp_event = next(r for e, r in events if e == "experiment/result")
    assert exp_event["returncode"] == 0
    assert "OK" in exp_event["stdout"]


def test_plugins_fail_safely_independently(tmp_path):
    """If one plugin fails, others continue."""
    from labagent_experiment_runner.plugin import ExperimentRunnerPlugin
    from labagent_self_reviewer.plugin import SelfReviewerPlugin
    from labagent_latex_writer.plugin import LatexWriterPlugin

    # LLM that crashes for everything
    def bad_llm(s, u, **kw):
        raise RuntimeError("LLM dead")
    ctx = Context()
    ctx.register("llm_call", bad_llm)
    er = ExperimentRunnerPlugin(timeout_s=2)
    er.setup(ctx)
    sr = SelfReviewerPlugin(out_dir=tmp_path / ".reviews")
    sr.setup(ctx)
    lw = LatexWriterPlugin(out_dir=tmp_path / ".latex")
    lw.setup(ctx)

    events = []
    for ev in ["experiment/result", "review/result", "paper/latex"]:
        ctx.on(ev, lambda r, e=ev: events.append((e, r)))

    ctx.emit("step/end", {"step": "code", "run_id": "r1", "result": {"output": "```python\nprint('hi')\n```"}})
    ctx.emit("session/end", {"run_id": "r1", "paper_md": "# Title\n\n## Abstract\n\nContent."})

    # experiment_runner still ran code (it's synchronous, no LLM)
    exp = next((r for t, r in events if t == "experiment/result"), None)
    assert exp and exp["returncode"] == 0
    # self-review emits with error but doesn't crash
    rev = next((r for t, r in events if t == "review/result"), None)
    assert rev and "error" in rev
    # latex_writer doesn't need LLM, so it should succeed
    tex = next((r for t, r in events if t == "paper/latex"), None)
    assert tex and "\\documentclass" in tex["tex"]
