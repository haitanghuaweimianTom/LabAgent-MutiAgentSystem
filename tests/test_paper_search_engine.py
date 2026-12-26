"""Tests for PaperSearchEngine with code detection and literature tiering."""

from unittest.mock import MagicMock, patch
import urllib.error
import pytest

from src.tools.paper_search_engine import (
    PaperSearchEngine,
    PaperItem,
    ReferenceTier,
    LiteratureSearchResult,
    _detect_code_availability,
    _extract_search_keywords,
)


def test_code_availability_detector():
    # 1. Text with GitHub URL in dict
    d1 = {
        "title": "Efficient Opt",
        "abstract": "We propose an efficient algorithm. The official code is available at https://github.com/mit-han-lab/efficient-opt",
        "comment": "",
    }
    has_code, url = PaperSearchEngine._detect_code_availability(d1)
    assert has_code is True
    assert "github.com/mit-han-lab/efficient-opt" in (url or "")

    # 1b. Direct string and keyword detection via standalone _detect_code_availability
    has_code_s, url_s = _detect_code_availability(
        "We propose an efficient algorithm. The official code is available at https://github.com/mit-han-lab/efficient-opt",
        comment="",
        title="Efficient Opt",
    )
    assert has_code_s is True
    assert "github.com/mit-han-lab/efficient-opt" in (url_s or "")

    # 2. Text with GitLab URL
    d2 = {
        "title": "Routing",
        "abstract": "Source code: https://gitlab.com/open-research/routing-algo.git",
        "comment": "",
    }
    has_code2, url2 = PaperSearchEngine._detect_code_availability(d2)
    assert has_code2 is True
    assert "gitlab.com/open-research/routing-algo" in (url2 or "")

    # 3. Pure theoretical text without code
    d3 = {
        "title": "Theoretical Proofs",
        "abstract": "We prove the convergence rate under convexity assumptions with no empirical evaluation.",
        "comment": "Pure Theory",
    }
    has_code3, url3 = PaperSearchEngine._detect_code_availability(d3)
    assert has_code3 is False
    assert url3 is None


def test_detect_code_trailing_punctuation_and_formatting():
    """Verify stripping of trailing punctuation and normalization of repos."""
    cases = [
        ("(https://github.com/org/repo).", "https://github.com/org/repo"),
        ("[https://github.com/org/repo]", "https://github.com/org/repo"),
        ("https://github.com/org/repo;", "https://github.com/org/repo"),
        ("<https://github.com/org/repo>", "https://github.com/org/repo"),
        ("github.com/deepmind/alphafold", "https://github.com/deepmind/alphafold"),
        ("https://gitlab.com/research/pinn-traffic.git", "https://gitlab.com/research/pinn-traffic"),
    ]
    for raw_text, expected in cases:
        has_code, url = _detect_code_availability(raw_text)
        assert has_code is True, f"Failed on {raw_text}"
        assert url == expected, f"Expected {expected}, got {url}"


def test_detect_code_filters_reserved_routes():
    """Verify that non-repository paths (topics, settings, etc.) are ignored."""
    has_code, url = _detect_code_availability("We study https://github.com/topics/deep-learning in software engineering.")
    assert has_code is False
    assert url is None

    has_code2, url2 = _detect_code_availability("See github.com platform features.")
    assert has_code2 is False
    assert url2 is None


def test_reference_tier_and_paper_item_models():
    """Verify ReferenceTier and PaperItem validation and serialization."""
    assert ReferenceTier.TIER1_CODE_AVAILABLE.value == "tier1_code_available"
    assert ReferenceTier.TIER2_IDEA_ONLY.value == "tier2_idea_only"

    p1 = PaperItem(
        title="Benchmark Paper",
        authors=["Alice", "Bob"],
        year="2024",
        abstract="Benchmark abstract",
        url="http://arxiv.org/abs/2401.00001",
        has_official_code=True,
        code_url="https://github.com/alice/repo",
        tier=ReferenceTier.TIER1_CODE_AVAILABLE,
        relevance_score=0.9,
    )
    assert p1.has_official_code is True
    assert p1.tier == ReferenceTier.TIER1_CODE_AVAILABLE
    d = p1.to_dict()
    assert d["tier"] == "tier1_code_available"

    # Auto-synchronization test
    p2 = PaperItem(
        title="Theoretical Idea",
        authors=["Charlie"],
        year="2023",
        abstract="Idea abstract",
        url="http://arxiv.org/abs/2301.00001",
        has_official_code=False,
        tier=ReferenceTier.TIER1_CODE_AVAILABLE,  # Conflicts with has_official_code=False
    )
    assert p2.tier == ReferenceTier.TIER2_IDEA_ONLY


def test_paper_search_tiering():
    engine = PaperSearchEngine(offline_mode=True)
    res: LiteratureSearchResult = engine.search_papers("bike sharing dynamic repositioning and scheduling")

    assert res.total_found > 0
    # Tier 1 papers must have official code
    assert len(res.tier1_papers) > 0
    for p in res.tier1_papers:
        assert p.tier == ReferenceTier.TIER1_CODE_AVAILABLE
        assert p.has_official_code is True
        assert p.code_url is not None
        assert "github.com" in p.code_url or "gitlab.com" in p.code_url

    # Tier 2 papers must NOT have code
    assert len(res.tier2_papers) > 0
    for p in res.tier2_papers:
        assert p.tier == ReferenceTier.TIER2_IDEA_ONLY
        assert p.has_official_code is False
        assert p.code_url is None

    # Mutual exclusion
    t1_titles = {p.title for p in res.tier1_papers}
    t2_titles = {p.title for p in res.tier2_papers}
    assert t1_titles.isdisjoint(t2_titles)
    assert res.total_found == len(res.tier1_papers) + len(res.tier2_papers)


def test_search_papers_network_failure_fallback():
    """Verify automatic graceful degradation to offline corpus when network fails."""
    engine = PaperSearchEngine(offline_mode=False, max_retries=1, timeout=1.0)
    with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("Connection refused")):
        res = engine.search_papers("traffic flow congestion optimization")
        assert res.total_found > 0
        assert len(res.tier1_papers) > 0
        assert len(res.tier2_papers) > 0


def test_search_papers_mock_arxiv_xml():
    """Verify Atom XML parsing from arXiv feed into Tier 1 and Tier 2."""
    mock_atom_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
      <entry>
        <id>http://arxiv.org/abs/2301.12345v1</id>
        <title>Deep Routing Optimization with Code</title>
        <summary>We solve VRP. Code is available at https://github.com/lab/routing-bench.</summary>
        <published>2023-01-10T00:00:00Z</published>
        <author><name>Alice Johnson</name></author>
        <arxiv:comment>Code: https://github.com/lab/routing-bench</arxiv:comment>
      </entry>
      <entry>
        <id>http://arxiv.org/abs/2302.54321v1</id>
        <title>Theoretical Analysis of Convex Flows</title>
        <summary>Purely theoretical analysis with no code repository.</summary>
        <published>2023-02-15T00:00:00Z</published>
        <author><name>Bob Smith</name></author>
        <arxiv:comment>Pure Theory</arxiv:comment>
      </entry>
    </feed>
    """

    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.read.return_value = mock_atom_xml
    mock_resp.__enter__.return_value = mock_resp
    mock_resp.__exit__.return_value = None

    engine = PaperSearchEngine(offline_mode=False)
    with patch("urllib.request.urlopen", return_value=mock_resp):
        res = engine.search_papers("routing flow optimization")
        assert res.total_found == 2
        assert len(res.tier1_papers) == 1
        assert len(res.tier2_papers) == 1
        assert res.tier1_papers[0].title == "Deep Routing Optimization with Code"
        assert res.tier1_papers[0].has_official_code is True
        assert res.tier1_papers[0].code_url == "https://github.com/lab/routing-bench"
        assert res.tier2_papers[0].title == "Theoretical Analysis of Convex Flows"
        assert res.tier2_papers[0].has_official_code is False
        assert res.tier2_papers[0].code_url is None


def test_chinese_query_term_expansion():
    """Verify Chinese problem statement translates domain keywords to English."""
    terms = _extract_search_keywords("共享单车调度与潮汐供需平衡")
    assert any("bike" in t for t in terms)
    assert any("rebalancing" in t or "scheduling" in t for t in terms)


def test_mcm_mechanism_search():
    engine = PaperSearchEngine(offline_mode=True)
    # 1. Epidemic topic
    mech_epidemic = engine.search_mcm_mechanisms("针对新型病毒传播趋势，建立微分方程预测感染人数峰值")
    assert len(mech_epidemic) >= 1
    assert any("SIR" in m["name"] or "SEIR" in m["name"] for m in mech_epidemic)
    assert "基本再生数" in mech_epidemic[0]["equation"]

    # 2. Traffic congestion topic
    mech_traffic = engine.search_mcm_mechanisms("城市道路车流量高峰期拥堵时延分析与配流")
    assert len(mech_traffic) >= 1
    assert any("BPR" in m["name"] for m in mech_traffic)

    # 3. Lotka-Volterra ecology topic
    mech_eco = engine.search_mcm_mechanisms("草原狼与野兔种群竞争演化动力学模拟")
    assert len(mech_eco) >= 1
    assert any("Lotka-Volterra" in m["name"] for m in mech_eco)

    # 4. Queueing theory topic
    mech_queue = engine.search_mcm_mechanisms("医院急诊挂号窗口服务台排队等待时间与服务率优化")
    assert len(mech_queue) >= 1
    assert any("M/M/s" in m["name"] for m in mech_queue)

    # 5. Inventory EOQ topic
    mech_inv = engine.search_mcm_mechanisms("突发灾害应急物资仓储订货批量与报童缺货风险优化")
    assert len(mech_inv) >= 1
    assert any("EOQ" in m["name"] or "报童" in m["name"] for m in mech_inv)

    # 6. Heat conduction topic
    mech_heat = engine.search_mcm_mechanisms("高温防护服材料热传导与温度场对流扩散偏微分方程")
    assert len(mech_heat) >= 1
    assert any("热传导" in m["name"] for m in mech_heat)

    # 7. Unmatched arbitrary statement fallback
    mech_fallback = engine.search_mcm_mechanisms("某种完全虚构的无关联奇特命题 XYZ-999")
    assert len(mech_fallback) >= 1
    for m in mech_fallback:
        assert "name" in m
        assert "equation" in m
        assert "assumptions" in m
        assert "suggested_usage" in m


def test_prompt_formatting():
    engine = PaperSearchEngine(offline_mode=True)
    res = engine.search_papers("deep learning forecasting")
    formatted = engine.format_for_prompt(res)

    assert "【Tier 1 主对比基线 (带开源代码)】" in formatted
    assert "【Tier 2 概念与思路参考 (无开源代码)】" in formatted
    assert "代码仓库 URL" in formatted
    assert "Baseline 对比原则" in formatted
    assert "Idea 融合原则" in formatted


def test_prompt_formatting_empty_tiers():
    """Verify prompt formatting when one of the tiers is empty."""
    p_t1 = PaperItem(
        title="Paper With Code",
        authors=["Alice"],
        year="2023",
        abstract="Code abstract",
        url="http://arxiv.org/abs/1",
        has_official_code=True,
        code_url="https://github.com/alice/code",
        tier=ReferenceTier.TIER1_CODE_AVAILABLE,
    )
    res1 = LiteratureSearchResult(
        query="test query 1",
        tier1_papers=[p_t1],
        tier2_papers=[],
        total_found=1,
    )
    formatted1 = PaperSearchEngine.format_for_prompt(res1)
    assert "无仅概念性参考文献" in formatted1

    p_t2 = PaperItem(
        title="Theoretical Paper",
        authors=["Bob"],
        year="2023",
        abstract="Theory abstract",
        url="http://arxiv.org/abs/2",
        has_official_code=False,
        tier=ReferenceTier.TIER2_IDEA_ONLY,
    )
    res2 = LiteratureSearchResult(
        query="test query 2",
        tier1_papers=[],
        tier2_papers=[p_t2],
        total_found=1,
    )
    formatted2 = PaperSearchEngine.format_for_prompt(res2)
    assert "未检出带官方开源代码的论文" in formatted2


def test_real_arxiv_smoke_test():
    """Live smoke test against arXiv API with graceful fallback verification."""
    engine = PaperSearchEngine(offline_mode=False, timeout=5.0)
    res = engine.search_papers("traffic congestion optimization", max_results=3)
    assert isinstance(res, LiteratureSearchResult)
    assert res.total_found > 0
    assert res.total_found == len(res.tier1_papers) + len(res.tier2_papers)
