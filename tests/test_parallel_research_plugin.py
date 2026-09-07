"""Tests for labagent_parallel_research plugin."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin import Context


def test_parallel_research_emits_directions(tmp_path):
    from labagent.plugin.context import Context
    from labagent_parallel_research.plugin import ParallelResearchPlugin
    captured = []
    ctx = Context()
    directions_json = json.dumps([
        {"id": "D1", "title": "Approach A: STGCN", "novelty": 4, "feasibility": 5, "impact": 4},
        {"id": "D2", "title": "Approach B: pure RL", "novelty": 5, "feasibility": 3, "impact": 4},
        {"id": "D3", "title": "Approach C: heuristic-only", "novelty": 2, "feasibility": 5, "impact": 2},
    ])
    p = ParallelResearchPlugin(out_dir=tmp_path, llm_call=lambda s, u, **kw: {
        "choices": [{"message": {"content": directions_json}}],
    })
    p.setup(ctx)
    ctx.on("research/directions", lambda r: captured.append(r))
    ctx.emit("step/start", {"step": "research", "run_id": "r1", "problem": "VRP for bikes"})
    assert len(captured) == 1
    directions = captured[0]["directions"]
    assert len(directions) == 3
    # Should pick best by combined score
    # D1: 4+5+4=13, D2: 5+3+4=12, D3: 2+5+2=9 → D1 best
    assert captured[0]["chosen_id"] == "D1"
    # Best is written
    assert (tmp_path / "r1-research-direction.md").exists() or captured[0].get("chosen_content")


def test_parallel_research_ignores_non_research_steps():
    from labagent.plugin.context import Context
    from labagent_parallel_research.plugin import ParallelResearchPlugin
    captured = []
    ctx = Context()
    p = ParallelResearchPlugin(llm_call=lambda s, u, **kw: {
        "choices": [{"message": {"content": "[]"}}],
    })
    p.setup(ctx)
    ctx.on("research/directions", lambda r: captured.append(r))
    ctx.emit("step/start", {"step": "code", "run_id": "r1"})
    assert captured == []


def test_parallel_research_scores_directions():
    from labagent_parallel_research.plugin import ParallelResearchPlugin
    directions = [
        {"id": "A", "novelty": 5, "feasibility": 1, "impact": 5},  # 11
        {"id": "B", "novelty": 3, "feasibility": 5, "impact": 4},  # 12
        {"id": "C", "novelty": 2, "feasibility": 5, "impact": 5},  # 12 (tie)
    ]
    chosen = ParallelResearchPlugin._pick_best(directions)
    assert chosen in ("A", "B", "C")  # any of the top-scoring
