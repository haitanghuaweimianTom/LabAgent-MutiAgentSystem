"""Unit tests for Novelty Verification Matrix Engine."""

from unittest.mock import MagicMock
import pytest

from src.tools.novelty_matrix import (
    ComparisonDimension,
    NoveltyLevel,
    NoveltyCell,
    NoveltyMatrix,
    NoveltyVerificationEngine,
    DIMENSION_DISPLAY_NAMES,
    NOVELTY_LEVEL_SCORES,
    DIMENSION_WEIGHTS,
)
from src.tools.paper_search_engine import (
    PaperSearchEngine,
    PaperItem,
    ReferenceTier,
    LiteratureSearchResult,
)


def test_comparison_dimensions_enum():
    """Verify all 8 comparison dimensions and alias tolerance."""
    expected_values = [
        "research_scenario",
        "theoretical_assumption",
        "computational_architecture",
        "validation_dataset",
        "core_contribution",
        "evaluation_metric",
        "scalabability",
        "real_world_deployment",
    ]
    actual_values = [d.value for d in ComparisonDimension]
    assert sorted(actual_values) == sorted(expected_values)

    # Test alias mapping for scalability
    assert ComparisonDimension("scalabability") == ComparisonDimension.SCALABABILITY
    assert ComparisonDimension("scalability") == ComparisonDimension.SCALABABILITY
    assert ComparisonDimension("SCALABILITY") == ComparisonDimension.SCALABABILITY


def test_novelty_cell_and_matrix_models():
    """Verify NoveltyCell and NoveltyMatrix Pydantic data model instantiation."""
    cell = NoveltyCell(
        dimension=ComparisonDimension.CORE_CONTRIBUTION,
        baseline_description="Standard static Q-learning",
        proposed_description="Physics-informed graph neural dynamics",
        is_novel=True,
        novelty_level="significant",
        evidence_ref="Kool et al., 2019 (https://github.com/org/repo)",
    )
    assert cell.is_novel is True
    assert cell.novelty_level == "significant"
    assert cell.dimension == ComparisonDimension.CORE_CONTRIBUTION

    matrix = NoveltyMatrix(
        research_topic="Urban Bike Rebalancing",
        baseline_paper_title="Attention, Learn to Solve Routing Problems!",
        baseline_paper_authors="Wouter Kool, Herke van Hoof, Max Welling",
        baseline_paper_year="2019",
        proposed_method_name="PIGNN-Dispatch",
        dimensions=[cell],
        overall_novelty_score=0.6,
        overall_novelty_level="significant",
        novelty_summary="Significant novelty demonstrated.",
        unsupported_claims_detected=[],
    )
    assert matrix.research_topic == "Urban Bike Rebalancing"
    assert matrix.overall_novelty_score == 0.6
    assert len(matrix.dimensions) == 1


def test_detect_unsupported_claims_boastful_and_clean():
    """Verify detection of boastful/unsupported claims in Chinese and English."""
    engine = NoveltyVerificationEngine()

    # 1. Prohibited boastful phrase from requirements
    boastful_text_zh = (
        "本工作具有重大开创性，首次提出了基于全局守恒的动态调度算法，彻底解决了城市拥堵问题。"
    )
    claims_zh = engine.detect_unsupported_claims(boastful_text_zh)
    assert len(claims_zh) >= 2
    assert any("重大开创性" in c for c in claims_zh)
    assert any("彻底解决" in c or "首次提出" in c for c in claims_zh)

    # 2. English boastful phrases
    boastful_text_en = (
        "Our method is the first to propose this framework and constitutes a groundbreaking breakthrough. "
        "It completely solves the VRP with flawless efficiency."
    )
    claims_en = engine.detect_unsupported_claims(boastful_text_en)
    assert len(claims_en) >= 2
    assert any("first to propose" in c.lower() or "breakthrough" in c.lower() for c in claims_en)
    assert any("completely solve" in c.lower() or "flawless" in c.lower() for c in claims_en)

    # 3. Clean scientific text with no unsupported claims
    clean_text = (
        "We present a hybrid formulation coupling macroscopic fluid equations with deep reinforcement learning. "
        "Empirical results on the NYC CitiBike dataset demonstrate a 14.2% reduction in rebalancing delay "
        "compared to the static baseline under specific peak hour conditions."
    )
    claims_clean = engine.detect_unsupported_claims(clean_text)
    assert len(claims_clean) == 0


def test_calculate_overall_score_level_weights():
    """Verify weighting calculation: breakthrough=1.0, significant=0.6, incremental=0.2, no_novelty=0.0."""
    engine = NoveltyVerificationEngine()

    def make_cells(levels):
        dims = list(ComparisonDimension)
        return [
            NoveltyCell(
                dimension=dims[i % len(dims)],
                baseline_description="B",
                proposed_description="P",
                is_novel=lvl in ("breakthrough", "significant"),
                novelty_level=lvl,
            )
            for i, lvl in enumerate(levels)
        ]

    # Equal weights for exact mathematical verification
    equal_weights = {d: 1.0 for d in ComparisonDimension}

    # All breakthrough -> 1.0
    cells_breakthrough = make_cells(["breakthrough"] * 8)
    score_bt = engine._calculate_overall_score(cells_breakthrough, dimension_weights=equal_weights)
    assert score_bt == pytest.approx(1.0, abs=1e-3)

    # All significant -> 0.6
    cells_sig = make_cells(["significant"] * 8)
    score_sig = engine._calculate_overall_score(cells_sig, dimension_weights=equal_weights)
    assert score_sig == pytest.approx(0.6, abs=1e-3)

    # All incremental -> 0.2
    cells_inc = make_cells(["incremental"] * 8)
    score_inc = engine._calculate_overall_score(cells_inc, dimension_weights=equal_weights)
    assert score_inc == pytest.approx(0.2, abs=1e-3)

    # All no_novelty -> 0.0
    cells_none = make_cells(["no_novelty"] * 8)
    score_none = engine._calculate_overall_score(cells_none, dimension_weights=equal_weights)
    assert score_none == pytest.approx(0.0, abs=1e-3)

    # Mixed: 4 significant (0.6) + 4 incremental (0.2) -> (2.4 + 0.8) / 8 = 0.40
    cells_mix = make_cells(["significant"] * 4 + ["incremental"] * 4)
    score_mix = engine._calculate_overall_score(cells_mix, dimension_weights=equal_weights)
    assert score_mix == pytest.approx(0.40, abs=1e-3)

    # Empty list edge case
    assert engine._calculate_overall_score([]) == 0.0


def test_evaluate_cell_novelty_levels():
    """Test novelty level classification rules (no_novelty, incremental, significant, breakthrough)."""
    engine = NoveltyVerificationEngine()

    # Rule 1: Practically identical -> no_novelty
    is_nov1, lvl1 = engine._evaluate_cell_novelty(
        dimension=ComparisonDimension.RESEARCH_SCENARIO,
        baseline_desc="Static vehicle routing problem with Euclidean distances",
        proposed_desc="Static vehicle routing problem with Euclidean distances",
    )
    assert is_nov1 is False
    assert lvl1 == NoveltyLevel.NO_NOVELTY.value

    # Rule 2: Minor tuning -> incremental
    is_nov2, lvl2 = engine._evaluate_cell_novelty(
        dimension=ComparisonDimension.COMPUTATIONAL_ARCHITECTURE,
        baseline_desc="ResNet-50 backbone with standard Adam optimizer",
        proposed_desc="ResNet-50 backbone with minor parameter tuning and learning rate adjustments",
    )
    assert is_nov2 is False
    assert lvl2 == NoveltyLevel.INCREMENTAL.value

    # Rule 3: Substantial improvement -> significant
    is_nov3, lvl3 = engine._evaluate_cell_novelty(
        dimension=ComparisonDimension.THEORETICAL_ASSUMPTION,
        baseline_desc="Assumes stationary arrival distribution and static inventory",
        proposed_desc="Incorporates dynamic non-stationary customer arrivals and physics-informed conservation laws",
    )
    assert is_nov3 is True
    assert lvl3 == NoveltyLevel.SIGNIFICANT.value

    # Rule 4: Reformulation / paradigm shift -> breakthrough
    is_nov4, lvl4 = engine._evaluate_cell_novelty(
        dimension=ComparisonDimension.CORE_CONTRIBUTION,
        baseline_desc="Local heuristic neighborhood search",
        proposed_desc="A fundamental paradigm shift that redefines problem formulation with closed-form solutions",
    )
    assert is_nov4 is True
    assert lvl4 == NoveltyLevel.BREAKTHROUGH.value


def test_generate_novelty_cells_covers_all_8_dimensions():
    """Verify that _generate_novelty_cells produces exactly 8 cells matching all dimensions."""
    engine = NoveltyVerificationEngine()
    baseline = {
        "title": "Attention Routing",
        "authors": "Wouter Kool et al.",
        "year": "2019",
        "abstract": "Reinforcement learning for TSP and VRP with attention mechanisms.",
        "code_url": "https://github.com/wouterkool/attention-learn-to-route",
    }
    proposed_desc = (
        "We propose a dynamic physics-informed dispatch method with O(N log N) scalability "
        "tested on real-world NYC CitiBike telemetry data with real-time edge deployment."
    )

    cells = engine._generate_novelty_cells(proposed_desc, baseline)
    assert len(cells) == 8

    covered_dims = [c.dimension for c in cells]
    for d in ComparisonDimension:
        assert d in covered_dims


def test_verify_novelty_end_to_end_structured():
    """Verify end-to-end verification with structured dictionary input."""
    engine = NoveltyVerificationEngine()

    baseline_paper = {
        "title": "Classical Traffic Signal Baseline",
        "authors": "Smith et al.",
        "year": "2020",
        "abstract": "Fixed-time traffic signals based on historical census flows.",
    }

    proposed_struct = {
        "method_name": "Adaptive-Flow-PINN",
        "research_scenario": "Dynamic urban arterial networks under tidal flow congestion",
        "theoretical_assumption": "Nonlinear Lighthill-Whitham-Richards conservation PDE",
        "computational_architecture": "Physics-informed graph convolutional network",
        "validation_dataset": "Real-world inductive loop telemetry from 500 intersections",
        "core_contribution": "Couples conservation laws with multi-agent reinforcement learning",
        "evaluation_metric": "Arterial delay and fuel consumption reduction",
        "scalabability": "Distributed asynchronous updates scalable to 10,000 nodes",
        "real_world_deployment": "Deployed on edge controllers with sub-50ms inference latency",
    }

    matrix = engine.verify_novelty(
        research_topic="Urban Traffic Signal Control",
        proposed_method_description=proposed_struct,
        baseline_papers=[baseline_paper],
        proposed_method_name="Adaptive-Flow-PINN",
    )

    assert matrix.proposed_method_name == "Adaptive-Flow-PINN"
    assert matrix.baseline_paper_title == "Classical Traffic Signal Baseline"
    assert matrix.overall_novelty_score > 0.45
    assert matrix.overall_novelty_level in ("significant", "breakthrough")
    assert len(matrix.dimensions) == 8
    assert len(matrix.unsupported_claims_detected) == 0


def test_verify_novelty_with_unsupported_claims_flagged():
    """Verify that unsupported boastful claims are flagged and logged in matrix."""
    engine = NoveltyVerificationEngine()

    boastful_desc = (
        "本工作具有重大开创性，首次提出了基于超级注意力网络的全局调度算法，彻底解决了所有时延问题。"
    )

    matrix = engine.verify_novelty(
        research_topic="VRP Dispatch",
        proposed_method_description=boastful_desc,
        proposed_method_name="UltraSolver",
    )

    assert len(matrix.unsupported_claims_detected) >= 2
    assert "WARNING" in matrix.novelty_summary
    assert "unsubstantiated" in matrix.novelty_summary.lower()


def test_format_for_paper_markdown():
    """Verify that format_for_paper renders valid Markdown table and audit report."""
    engine = NoveltyVerificationEngine()

    cells = [
        NoveltyCell(
            dimension=dim,
            baseline_description=f"Baseline spec for {dim.value}",
            proposed_description=f"Proposed spec for {dim.value}",
            is_novel=True,
            novelty_level="significant",
            evidence_ref="Paper Eq. 3",
        )
        for dim in ComparisonDimension
    ]

    matrix = NoveltyMatrix(
        research_topic="Epidemic Parameter Estimation",
        baseline_paper_title="SEIR Baseline",
        baseline_paper_authors="Raissi et al.",
        baseline_paper_year="2021",
        proposed_method_name="PINN-SEIR-Plus",
        dimensions=cells,
        overall_novelty_score=0.6,
        overall_novelty_level="significant",
        novelty_summary="Valid significant advancement observed.",
        unsupported_claims_detected=[],
    )

    md = engine.format_for_paper(matrix)

    # Check Markdown headers and table structure
    assert "### Academic Novelty & Literature Comparison Matrix" in md
    assert "| Comparison Dimension | Baseline Specification |" in md
    assert "**SEIR Baseline**" in md or "*SEIR Baseline*" in md
    assert "PINN-SEIR-Plus" in md
    assert "Operational Boundaries & Assumptions" in md
    assert "- **STATUS**: `PASS`" in md

    # Test formatting when claims are flagged
    matrix.unsupported_claims_detected = ["Claim '彻底解决'"]
    md_flagged = engine.format_for_paper(matrix)
    assert "- **STATUS**: `FLAGGED`" in md_flagged
    assert "[VIOLATION] Claim '彻底解决'" in md_flagged


def test_integration_with_paper_search_engine_offline():
    """Verify integration with PaperSearchEngine in offline mode."""
    # Instantiate offline PaperSearchEngine
    search_engine = PaperSearchEngine(offline_mode=True)
    novelty_engine = NoveltyVerificationEngine(paper_search=search_engine)

    # Call verify_novelty without passing baseline_papers -> should automatically retrieve
    matrix = novelty_engine.verify_novelty(
        research_topic="vehicle routing problem scheduling",
        proposed_method_description=(
            "We propose a dynamic dispatch algorithm for large-scale vehicle routing "
            "with physics-informed constraints."
        ),
        proposed_method_name="Dynamic-VRP-Flow",
    )

    # Baseline should be auto-retrieved from offline corpus
    assert matrix.baseline_paper_title != ""
    assert "Kool" in matrix.baseline_paper_authors or "Attention" in matrix.baseline_paper_title or matrix.baseline_paper_year != ""
    assert len(matrix.dimensions) == 8
    assert matrix.overall_novelty_score >= 0.0


def test_integration_with_mocked_paper_search():
    """Verify integration when PaperSearchEngine returns custom mocked tiers."""
    mock_search = MagicMock()
    mock_item = PaperItem(
        title="Mocked Benchmark Paper",
        authors=["Alice Researcher", "Bob Engineer"],
        year="2024",
        abstract="Benchmark paper on multi-objective genetic algorithms.",
        url="http://arxiv.org/abs/2401.99999",
        has_official_code=True,
        code_url="https://github.com/alice/mocked-benchmark",
        tier=ReferenceTier.TIER1_CODE_AVAILABLE,
        relevance_score=0.95,
    )
    mock_search.search_papers.return_value = LiteratureSearchResult(
        query="multi-objective optimization",
        tier1_papers=[mock_item],
        tier2_papers=[],
        total_found=1,
    )

    engine = NoveltyVerificationEngine(paper_search=mock_search)
    matrix = engine.verify_novelty(
        research_topic="multi-objective optimization",
        proposed_method_description="We introduce an adaptive Pareto evolution scheme.",
        proposed_method_name="AdaptivePareto",
    )

    mock_search.search_papers.assert_called_once()
    assert matrix.baseline_paper_title == "Mocked Benchmark Paper"
    assert "Alice Researcher" in matrix.baseline_paper_authors
    assert matrix.baseline_paper_year == "2024"


def test_score_level_boundaries():
    """Verify threshold mapping in _determine_overall_level."""
    assert NoveltyVerificationEngine._determine_overall_level(0.85) == NoveltyLevel.BREAKTHROUGH.value
    assert NoveltyVerificationEngine._determine_overall_level(0.75) == NoveltyLevel.BREAKTHROUGH.value
    assert NoveltyVerificationEngine._determine_overall_level(0.749) == NoveltyLevel.SIGNIFICANT.value
    assert NoveltyVerificationEngine._determine_overall_level(0.45) == NoveltyLevel.SIGNIFICANT.value
    assert NoveltyVerificationEngine._determine_overall_level(0.449) == NoveltyLevel.INCREMENTAL.value
    assert NoveltyVerificationEngine._determine_overall_level(0.15) == NoveltyLevel.INCREMENTAL.value
    assert NoveltyVerificationEngine._determine_overall_level(0.149) == NoveltyLevel.NO_NOVELTY.value
    assert NoveltyVerificationEngine._determine_overall_level(0.0) == NoveltyLevel.NO_NOVELTY.value


def test_extract_dimension_text_and_aliases():
    """Verify alias mapping and explicit heading extraction in _extract_dimension_text."""
    engine = NoveltyVerificationEngine()

    source_dict = {
        "domain": "Urban Fleet Repositioning",
        "assumptions": "Nonlinear queueing dynamics",
        "architecture": "GNN + Actor-Critic",
        "dataset": "Chicago Divvy Bikes",
        "contribution": "Decentralized consensus",
        "metrics": "Peak waiting time",
        "scalability": "Sub-linear complexity O(log N)",
        "deployment": "Embedded edge devices",
    }

    assert "Urban Fleet" in engine._extract_dimension_text(source_dict, ComparisonDimension.RESEARCH_SCENARIO)
    assert "Nonlinear queueing" in engine._extract_dimension_text(source_dict, ComparisonDimension.THEORETICAL_ASSUMPTION)
    assert "Actor-Critic" in engine._extract_dimension_text(source_dict, ComparisonDimension.COMPUTATIONAL_ARCHITECTURE)
    assert "Chicago Divvy" in engine._extract_dimension_text(source_dict, ComparisonDimension.VALIDATION_DATASET)
    assert "Decentralized" in engine._extract_dimension_text(source_dict, ComparisonDimension.CORE_CONTRIBUTION)
    assert "waiting time" in engine._extract_dimension_text(source_dict, ComparisonDimension.EVALUATION_METRIC)
    assert "Sub-linear" in engine._extract_dimension_text(source_dict, ComparisonDimension.SCALABABILITY)
    assert "Embedded edge" in engine._extract_dimension_text(source_dict, ComparisonDimension.REAL_WORLD_DEPLOYMENT)

    # Chinese heading extraction
    heading_text = (
        "【研究场景与问题范式】: 复杂海区多浮标协同定位\n"
        "【理论假设与先验条件】: 水下声速非均匀分层折射模型\n"
        "【核心机制与主要贡献】: 引入物理射线追踪闭环校正\n"
    )
    assert "海区多浮标" in engine._extract_dimension_text(heading_text, ComparisonDimension.RESEARCH_SCENARIO)
    assert "水下声速" in engine._extract_dimension_text(heading_text, ComparisonDimension.THEORETICAL_ASSUMPTION)
    assert "射线追踪" in engine._extract_dimension_text(heading_text, ComparisonDimension.CORE_CONTRIBUTION)


def test_verify_novelty_fallback_without_baselines_and_search():
    """Verify that verify_novelty synthesizes a canonical fallback when no baselines provided."""
    engine = NoveltyVerificationEngine(paper_search=None)
    matrix = engine.verify_novelty(
        research_topic="Battery Thermal Runaway",
        proposed_method_description="Phase change cooling for EV battery packs.",
        baseline_papers=None,
    )
    assert "Battery Thermal Runaway" in matrix.baseline_paper_title
    assert matrix.baseline_paper_year == "2023"
    assert len(matrix.dimensions) == 8


def test_verify_novelty_paper_search_exception_resilience():
    """Verify that verify_novelty recovers gracefully if paper_search raises an exception."""
    broken_search = MagicMock()
    broken_search.search_papers.side_effect = RuntimeError("Network timeout or connection refused")

    engine = NoveltyVerificationEngine(paper_search=broken_search)
    matrix = engine.verify_novelty(
        research_topic="Epidemic Spread",
        proposed_method_description="SEIR model with graph attention.",
        baseline_papers=None,
    )
    assert matrix.baseline_paper_title != ""
    assert len(matrix.dimensions) == 8


def test_explicit_cell_level_and_evidence_override():
    """Verify that structured input with explicit novelty_level and evidence_ref is respected."""
    engine = NoveltyVerificationEngine()

    proposed_struct = {
        "core_contribution": {
            "novelty_level": "breakthrough",
            "evidence_ref": "Theorem 4.1 in Supplementary Material",
        },
        "scalabability": {
            "novelty_level": "incremental",
            "evidence_ref": "Empirical runtime logs",
        },
    }

    baseline = {"title": "Base", "year": "2022"}
    cells = engine._generate_novelty_cells(proposed_struct, baseline)
    core_cell = next(c for c in cells if c.dimension == ComparisonDimension.CORE_CONTRIBUTION)
    scale_cell = next(c for c in cells if c.dimension == ComparisonDimension.SCALABABILITY)

    assert core_cell.novelty_level == "breakthrough"
    assert core_cell.is_novel is True
    assert core_cell.evidence_ref == "Theorem 4.1 in Supplementary Material"

    assert scale_cell.novelty_level == "incremental"
    assert scale_cell.is_novel is False
    assert scale_cell.evidence_ref == "Empirical runtime logs"


def test_pydantic_serialization_roundtrip():
    """Verify Pydantic serialization and deserialization roundtrip for NoveltyMatrix."""
    cell = NoveltyCell(
        dimension=ComparisonDimension.RESEARCH_SCENARIO,
        baseline_description="Standard scenario",
        proposed_description="Complex multimodal scenario",
        is_novel=True,
        novelty_level="significant",
        evidence_ref="Section 3",
    )
    matrix = NoveltyMatrix(
        research_topic="Test Topic",
        baseline_paper_title="Baseline Paper",
        baseline_paper_authors="Author A, Author B",
        baseline_paper_year="2024",
        proposed_method_name="Method X",
        dimensions=[cell],
        overall_novelty_score=0.6,
        overall_novelty_level="significant",
        novelty_summary="Summary statement",
        unsupported_claims_detected=[],
    )

    dumped = matrix.model_dump()
    assert dumped["research_topic"] == "Test Topic"
    assert dumped["dimensions"][0]["dimension"] == "research_scenario"

    restored = NoveltyMatrix.model_validate(dumped)
    assert restored.research_topic == matrix.research_topic
    assert restored.overall_novelty_score == matrix.overall_novelty_score
    assert restored.dimensions[0].dimension == ComparisonDimension.RESEARCH_SCENARIO

