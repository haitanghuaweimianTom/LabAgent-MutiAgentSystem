"""Tests for labagent_paper_search plugin."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin import Context


def test_extract_search_terms_cn():
    from labagent_paper_search import _extract_search_terms
    terms = _extract_search_terms("针对城市共享单车的潮汐供需失衡,提出多目标协同调度方法")
    assert "bike sharing" in terms
    assert "rebalancing" in terms
    assert "demand supply" in terms
    assert "multi-objective" in terms


def test_extract_search_terms_en():
    from labagent_paper_search import _extract_search_terms
    terms = _extract_search_terms("reinforcement learning for vehicle routing optimization")
    assert "reinforcement" in terms
    assert "learning" in terms
    assert "vehicle" in terms
    assert "routing" in terms
    assert "optimization" in terms


def test_build_literature_block_empty():
    from labagent_paper_search import build_literature_block
    block = build_literature_block([])
    assert "No papers found" in block


def test_build_literature_block_with_papers():
    from labagent_paper_search import build_literature_block
    papers = [
        {
            "title": "Test Paper on Bike Sharing",
            "abstract": "This paper proposes a novel method for bike sharing rebalancing.",
            "authors": ["Alice", "Bob"],
            "year": "2024",
            "url": "http://arxiv.org/abs/2401.00001",
        },
        {
            "title": "Another Paper on RL",
            "abstract": "We use deep RL for dynamic vehicle routing.",
            "authors": ["Charlie"],
            "year": "2023",
            "url": "http://arxiv.org/abs/2301.00001",
        },
    ]
    block = build_literature_block(papers)
    assert "Test Paper on Bike Sharing" in block
    assert "Another Paper on RL" in block
    assert "Alice" in block
    assert "analyze gaps" in block.lower()


def test_paper_search_plugin_emits(tmp_path):
    from labagent_paper_search import PaperSearchPlugin
    captured = []
    ctx = Context()
    p = PaperSearchPlugin(max_papers=3)
    p.setup(ctx)
    ctx.on("paper_search/results", lambda r: captured.append(r))
    # Emit step/start for research
    ctx.emit("step/start", {
        "step": "research",
        "problem": "bike sharing rebalancing optimization",
    })
    # Should emit results (may have 0 papers if API fails, but event fires)
    assert len(captured) == 1
    assert "query" in captured[0]
    assert "papers" in captured[0]
    assert "block" in captured[0]


def test_paper_search_plugin_ignores_non_research():
    from labagent_paper_search import PaperSearchPlugin
    captured = []
    ctx = Context()
    p = PaperSearchPlugin()
    p.setup(ctx)
    ctx.on("paper_search/results", lambda r: captured.append(r))
    ctx.emit("step/start", {"step": "code", "problem": "test"})
    assert len(captured) == 0
