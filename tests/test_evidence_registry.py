"""
Unit tests for the Scientific Evidence Provenance & Claim Graph Module
(src/models/evidence_registry.py)
"""

import json
from pathlib import Path
import pytest

from src.models.evidence_registry import (
    ClaimType,
    EvidenceGraph,
    EvidenceStatus,
    ExperimentEvidence,
    LiteratureEvidence,
    PaperClaim,
    is_value_within_tolerance,
)


def test_enum_access_and_models():
    """Test Enum compatibility (uppercase and lowercase) and model initialization."""
    assert EvidenceStatus.VERIFIED == "verified"
    assert EvidenceStatus.verified == "verified"
    assert EvidenceStatus.DRIFTED == "drifted"
    assert EvidenceStatus.drifted == "drifted"
    assert EvidenceStatus.UNVERIFIED == "unverified"
    assert EvidenceStatus.REFUTED == "refuted"

    assert ClaimType.QUANTITATIVE_METRIC == "quantitative_metric"
    assert ClaimType.quantitative_metric == "quantitative_metric"
    assert ClaimType.TREND_OBSERVATION == "trend_observation"
    assert ClaimType.COMPARATIVE_SUPERIORITY == "comparative_superiority"
    assert ClaimType.THEORETICAL_ASSERTION == "theoretical_assertion"

    claim = PaperClaim(
        claim_id="CLAIM-001",
        statement="Our algorithm reduces logistics cost by 12.5%.",
        claim_type=ClaimType.QUANTITATIVE_METRIC,
        paper_section="Results",
        expected_value=12.5,
        tolerance=0.05,
    )
    assert claim.evidence_status == EvidenceStatus.UNVERIFIED
    assert claim.tolerance == 0.05
    assert claim.experiment_refs == []
    assert claim.literature_refs == []


def test_tolerance_check_helper():
    """Test absolute and relative tolerance calculations."""
    # Absolute tolerance match
    assert is_value_within_tolerance(actual=12.52, expected=12.5, tolerance=0.05) is True
    # Drifts outside tolerance
    assert is_value_within_tolerance(actual=18.0, expected=12.5, tolerance=0.05) is False
    # Relative tolerance support
    assert is_value_within_tolerance(actual=102.0, expected=100.0, tolerance=0.05) is True
    # Zero expected value edge cases
    assert is_value_within_tolerance(actual=0.02, expected=0.0, tolerance=0.05) is True
    assert is_value_within_tolerance(actual=0.10, expected=0.0, tolerance=0.05) is False


def test_claim_registration_and_linking():
    """Test registering claims, experiment evidences, and literature evidences."""
    graph = EvidenceGraph()

    claim = PaperClaim(
        claim_id="CLAIM-001",
        statement="Proposed surrogate achieves 12.5% MSE reduction on CitiBike dataset.",
        claim_type=ClaimType.QUANTITATIVE_METRIC,
        paper_section="Results",
        expected_value=12.5,
        tolerance=0.05,
    )
    graph.add_claim(claim)

    exp = ExperimentEvidence(
        experiment_id="EXP-042",
        dataset_name="CitiBike-Oct",
        metric_name="cost_reduction",
        metric_value=12.52,
        metric_std=0.34,
        p_value=0.0031,
        confidence_interval=(11.9, 13.1),
        seeds=[42, 123, 456, 789, 1024],
        git_commit="a8b4c2d",
        script_path="scripts/run_citi_opt.py",
        raw_output_snippet="Epoch 100/100: mean_reduction=12.52%",
    )
    graph.add_experiment_evidence(exp)

    lit = LiteratureEvidence(
        bib_key="Smith2024Surrogate",
        arxiv_id="2505.14148",
        title="Deep Surrogates in Urban Optimization",
        supported_section="Section 3.2, p.4",
        quote_snippet="Standard baselines report at most 8.0% reduction.",
    )
    graph.add_literature_evidence(lit)

    # Link both evidences to the claim
    graph.link_claim_to_experiment("CLAIM-001", "EXP-042")
    graph.link_claim_to_literature("CLAIM-001", "Smith2024Surrogate")

    assert "EXP-042" in graph.claims["CLAIM-001"].experiment_refs
    assert "Smith2024Surrogate" in graph.claims["CLAIM-001"].literature_refs

    # Linking invalid IDs should raise KeyError
    with pytest.raises(KeyError):
        graph.link_claim_to_experiment("INVALID-CLAIM", "EXP-042")
    with pytest.raises(KeyError):
        graph.link_claim_to_experiment("CLAIM-001", "NON-EXISTENT-EXP")
    with pytest.raises(KeyError):
        graph.link_claim_to_literature("CLAIM-001", "NON-EXISTENT-BIB")


def test_verify_claims_success():
    """Test successful claim verification within tolerance."""
    graph = EvidenceGraph()

    # Quantitative claim
    c1 = PaperClaim(
        claim_id="CLAIM-QUANT",
        statement="Total logistics cost is reduced by 12.5%",
        claim_type=ClaimType.QUANTITATIVE_METRIC,
        paper_section="Abstract",
        expected_value=12.5,
        tolerance=0.05,
    )
    # Theoretical / Qualitative claim
    c2 = PaperClaim(
        claim_id="CLAIM-THEORY",
        statement="Convergence rate is sublinear under nonconvex constraints.",
        claim_type=ClaimType.THEORETICAL_ASSERTION,
        paper_section="Methodology",
    )
    graph.add_claim(c1)
    graph.add_claim(c2)

    exp = ExperimentEvidence(
        experiment_id="EXP-01",
        dataset_name="LogisticsNet",
        metric_name="cost_reduction",
        metric_value=12.51,  # within tolerance of 12.5
    )
    lit = LiteratureEvidence(
        bib_key="Boyd2004Convex",
        title="Convex Optimization",
        quote_snippet="Nonconvex sublinear convergence bounds hold under Theorem 4.",
    )
    graph.add_experiment_evidence(exp)
    graph.add_literature_evidence(lit)

    graph.link_claim_to_experiment("CLAIM-QUANT", "EXP-01")
    graph.link_claim_to_literature("CLAIM-THEORY", "Boyd2004Convex")

    verification_status = graph.verify_claims()

    assert verification_status["CLAIM-QUANT"] == EvidenceStatus.VERIFIED
    assert verification_status["CLAIM-THEORY"] == EvidenceStatus.VERIFIED
    assert graph.claims["CLAIM-QUANT"].evidence_status == EvidenceStatus.VERIFIED
    assert graph.claims["CLAIM-THEORY"].evidence_status == EvidenceStatus.VERIFIED


def test_verify_claims_drift_detection():
    """Test claim status transitions to drifted when experimental metric deviates beyond tolerance."""
    graph = EvidenceGraph()

    # Claim expects 12.5% reduction
    claim = PaperClaim(
        claim_id="CLAIM-002",
        statement="Our algorithm reduces total logistics cost by 12.5%",
        claim_type=ClaimType.QUANTITATIVE_METRIC,
        paper_section="Results",
        expected_value=12.5,
        tolerance=0.05,
    )
    graph.add_claim(claim)

    # Actual experiment gives 18.0% (difference of 5.5 exceeds tolerance)
    exp = ExperimentEvidence(
        experiment_id="EXP-RERUN-01",
        dataset_name="LogisticsBench",
        metric_name="cost_reduction",
        metric_value=18.0,
    )
    graph.add_experiment_evidence(exp)
    graph.link_claim_to_experiment("CLAIM-002", "EXP-RERUN-01")

    status_dict = graph.verify_claims()
    assert status_dict["CLAIM-002"] == EvidenceStatus.DRIFTED
    assert graph.claims["CLAIM-002"].evidence_status == EvidenceStatus.DRIFTED


def test_cascade_experiment_updated_trigger():
    """
    Test that rerunning an experiment triggers on_experiment_updated,
    marking affected claims as drifted and returning their IDs for downstream notification.
    """
    graph = EvidenceGraph()

    claim_a = PaperClaim(
        claim_id="CLAIM-A",
        statement="Reduces latency by 10.0 ms",
        claim_type=ClaimType.QUANTITATIVE_METRIC,
        paper_section="Results",
        expected_value=10.0,
        tolerance=0.1,  # Allows [9.0, 11.0]
    )
    claim_b = PaperClaim(
        claim_id="CLAIM-B",
        statement="Achieves 10.0 ms speedup in Section 4",
        claim_type=ClaimType.QUANTITATIVE_METRIC,
        paper_section="Discussion",
        expected_value=10.0,
        tolerance=0.1,
    )
    claim_unrelated = PaperClaim(
        claim_id="CLAIM-UNRELATED",
        statement="Memory consumption is bounded by 2GB",
        claim_type=ClaimType.QUANTITATIVE_METRIC,
        paper_section="Results",
        expected_value=2.0,
        tolerance=0.05,
    )
    graph.add_claim(claim_a)
    graph.add_claim(claim_b)
    graph.add_claim(claim_unrelated)

    initial_exp = ExperimentEvidence(
        experiment_id="EXP-LATENCY",
        dataset_name="NetworkBenchmark",
        metric_name="latency_reduction_ms",
        metric_value=10.02,
    )
    graph.add_experiment_evidence(initial_exp)
    graph.link_claim_to_experiment("CLAIM-A", "EXP-LATENCY")
    graph.link_claim_to_experiment("CLAIM-B", "EXP-LATENCY")

    # Initial verification: claims should be verified
    graph.verify_claims()
    assert graph.claims["CLAIM-A"].evidence_status == EvidenceStatus.VERIFIED
    assert graph.claims["CLAIM-B"].evidence_status == EvidenceStatus.VERIFIED

    # Experiment rerun produces drifted metric (15.5 ms vs expected 10.0 ms)
    rerun_exp = ExperimentEvidence(
        experiment_id="EXP-LATENCY",
        dataset_name="NetworkBenchmark",
        metric_name="latency_reduction_ms",
        metric_value=15.5,
        git_commit="f1e2d3c",
        raw_output_snippet="Updated latency average: 15.5ms",
    )
    affected_claims = graph.on_experiment_updated(rerun_exp)

    # Both CLAIM-A and CLAIM-B reference EXP-LATENCY and drifted
    assert sorted(affected_claims) == ["CLAIM-A", "CLAIM-B"]
    assert graph.claims["CLAIM-A"].evidence_status == EvidenceStatus.DRIFTED
    assert graph.claims["CLAIM-B"].evidence_status == EvidenceStatus.DRIFTED
    # Unrelated claim was untouched
    assert "CLAIM-UNRELATED" not in affected_claims

    # Now simulate another run where the bug is fixed and metric aligns again (10.05 ms)
    fixed_exp = ExperimentEvidence(
        experiment_id="EXP-LATENCY",
        dataset_name="NetworkBenchmark",
        metric_name="latency_reduction_ms",
        metric_value=10.05,
    )
    recovered_affected = graph.on_experiment_updated(fixed_exp)
    assert recovered_affected == []  # No claims drifted
    assert graph.claims["CLAIM-A"].evidence_status == EvidenceStatus.VERIFIED
    assert graph.claims["CLAIM-B"].evidence_status == EvidenceStatus.VERIFIED


def test_get_unsupported_claims():
    """Test extracting all claims lacking evidence or remaining unverified."""
    graph = EvidenceGraph()

    supported_claim = PaperClaim(
        claim_id="CLAIM-SUPPORTED",
        statement="Accuracy reaches 94.5%",
        claim_type=ClaimType.QUANTITATIVE_METRIC,
        paper_section="Results",
        expected_value=94.5,
        tolerance=0.01,
    )
    unsupported_claim_1 = PaperClaim(
        claim_id="CLAIM-ORPHAN-1",
        statement="Method can be generalized to quantum computing",
        claim_type=ClaimType.THEORETICAL_ASSERTION,
        paper_section="Conclusion",
        # No refs linked
    )
    unsupported_claim_2 = PaperClaim(
        claim_id="CLAIM-ORPHAN-2",
        statement="Inference is 3x faster than prior works",
        claim_type=ClaimType.COMPARATIVE_SUPERIORITY,
        paper_section="Introduction",
        # No refs linked
    )

    graph.add_claim(supported_claim)
    graph.add_claim(unsupported_claim_1)
    graph.add_claim(unsupported_claim_2)

    exp = ExperimentEvidence(
        experiment_id="EXP-ACC",
        dataset_name="ImageNet",
        metric_name="accuracy",
        metric_value=94.5,
    )
    graph.add_experiment_evidence(exp)
    graph.link_claim_to_experiment("CLAIM-SUPPORTED", "EXP-ACC")

    graph.verify_claims()

    unsupported = graph.get_unsupported_claims()
    unsupported_ids = [c.claim_id for c in unsupported]

    assert "CLAIM-ORPHAN-1" in unsupported_ids
    assert "CLAIM-ORPHAN-2" in unsupported_ids
    assert "CLAIM-SUPPORTED" not in unsupported_ids
    assert len(unsupported) == 2


def test_claim_provenance_and_summary():
    """Test complete provenance extraction and summary statistics."""
    graph = EvidenceGraph()

    claim = PaperClaim(
        claim_id="CLAIM-PROV",
        statement="Energy consumption drops by 20.0%",
        claim_type=ClaimType.QUANTITATIVE_METRIC,
        paper_section="Results",
        expected_value=20.0,
        tolerance=0.05,
    )
    graph.add_claim(claim)

    exp = ExperimentEvidence(
        experiment_id="EXP-ENG-01",
        dataset_name="SmartGrid2026",
        metric_name="energy_drop",
        metric_value=20.02,
        seeds=[1, 2, 3],
        git_commit="c0ffee1",
        raw_output_snippet="Energy saved: 20.02%",
    )
    lit = LiteratureEvidence(
        bib_key="EnergySurvey2025",
        title="Survey of Smart Grid Efficiencies",
        supported_section="Table 2",
        quote_snippet="Typical drops range from 15% to 22%.",
    )
    graph.add_experiment_evidence(exp)
    graph.add_literature_evidence(lit)
    graph.link_claim_to_experiment("CLAIM-PROV", "EXP-ENG-01")
    graph.link_claim_to_literature("CLAIM-PROV", "EnergySurvey2025")

    graph.verify_claims()

    provenance = graph.get_claim_provenance("CLAIM-PROV")
    assert provenance["is_fully_supported"] is True
    assert provenance["claim"]["claim_id"] == "CLAIM-PROV"
    assert len(provenance["experiments"]) == 1
    assert provenance["experiments"][0]["git_commit"] == "c0ffee1"
    assert len(provenance["literature"]) == 1
    assert provenance["literature"][0]["bib_key"] == "EnergySurvey2025"

    summary = graph.summary()
    assert summary["total_claims"] == 1
    assert summary["verified"] == 1
    assert summary["drifted"] == 0
    assert summary["unsupported_claim_rate"] == 0.0

    # Non-existent claim should raise KeyError
    with pytest.raises(KeyError):
        graph.get_claim_provenance("DOES-NOT-EXIST")


def test_json_serialization_and_deserialization(tmp_path: Path):
    """Test JSON serialization, file persistence, and roundtrip reconstruction."""
    graph = EvidenceGraph()

    claim = PaperClaim(
        claim_id="CLAIM-SERIAL-1",
        statement="Our solver achieves zero constraint violation.",
        claim_type=ClaimType.QUANTITATIVE_METRIC,
        paper_section="Results",
        expected_value=0.0,
        tolerance=0.001,
    )
    exp = ExperimentEvidence(
        experiment_id="EXP-SOLVER-01",
        dataset_name="MIPLib2026",
        metric_name="constraint_violation",
        metric_value=0.0,
        seeds=[100, 200],
    )
    lit = LiteratureEvidence(
        bib_key="Glover1986Tabu",
        title="Future paths for integer programming",
    )

    graph.add_claim(claim)
    graph.add_experiment_evidence(exp)
    graph.add_literature_evidence(lit)
    graph.link_claim_to_experiment("CLAIM-SERIAL-1", "EXP-SOLVER-01")
    graph.link_claim_to_literature("CLAIM-SERIAL-1", "Glover1986Tabu")
    graph.verify_claims()

    # 1. Direct to_json() string roundtrip
    json_str = graph.to_json()
    assert isinstance(json_str, str)
    data = json.loads(json_str)
    assert "CLAIM-SERIAL-1" in data["claims"]
    assert "EXP-SOLVER-01" in data["experiments"]

    restored_from_str = EvidenceGraph.from_json(json_str)
    assert restored_from_str.claims["CLAIM-SERIAL-1"].statement == claim.statement
    assert restored_from_str.claims["CLAIM-SERIAL-1"].evidence_status == EvidenceStatus.VERIFIED

    # 2. File persistence roundtrip
    file_path = tmp_path / "evidence_graph.json"
    graph.to_json(filepath=file_path)
    assert file_path.exists()

    restored_from_file = EvidenceGraph.from_json(file_path)
    assert len(restored_from_file.claims) == 1
    assert len(restored_from_file.experiments) == 1
    assert len(restored_from_file.literature) == 1
    assert restored_from_file.claims["CLAIM-SERIAL-1"].experiment_refs == ["EXP-SOLVER-01"]

    # Re-verify on restored graph
    new_status = restored_from_file.verify_claims()
    assert new_status["CLAIM-SERIAL-1"] == EvidenceStatus.VERIFIED


def test_empty_graph_and_multi_experiment_drift():
    """Test empty graph operations and claims referencing multiple experiments."""
    # 1. Empty graph
    empty_graph = EvidenceGraph()
    assert empty_graph.verify_claims() == {}
    assert empty_graph.get_unsupported_claims() == []
    empty_summary = empty_graph.summary()
    assert empty_summary["total_claims"] == 0
    assert empty_summary["unsupported_claim_rate"] == 0.0

    # 2. Claim linked to two experiments: one passes, one drifts
    graph = EvidenceGraph()
    claim = PaperClaim(
        claim_id="CLAIM-MULTI",
        statement="Improves throughput across both CPU and GPU by 50%",
        claim_type=ClaimType.QUANTITATIVE_METRIC,
        paper_section="Results",
        expected_value=50.0,
        tolerance=0.05,
    )
    graph.add_claim(claim)

    exp_cpu = ExperimentEvidence(
        experiment_id="EXP-CPU",
        dataset_name="ThroughputBench",
        metric_name="speedup",
        metric_value=50.01,  # within tolerance
    )
    exp_gpu = ExperimentEvidence(
        experiment_id="EXP-GPU",
        dataset_name="ThroughputBench",
        metric_name="speedup",
        metric_value=40.0,  # drifts! (diff 10.0 > 0.05)
    )
    graph.add_experiment_evidence(exp_cpu)
    graph.add_experiment_evidence(exp_gpu)

    graph.link_claim_to_experiment("CLAIM-MULTI", "EXP-CPU")
    graph.link_claim_to_experiment("CLAIM-MULTI", "EXP-GPU")

    status = graph.verify_claims()
    assert status["CLAIM-MULTI"] == EvidenceStatus.DRIFTED
    assert graph.claims["CLAIM-MULTI"].evidence_status == EvidenceStatus.DRIFTED


def test_scientific_evidence_full_fields():
    """Verify that all scientific fields (p_value, CI, seeds, git_commit, bib fields) are preserved."""
    exp = ExperimentEvidence(
        experiment_id="EXP-STAT-01",
        dataset_name="Synthetic-Logistics",
        metric_name="MSE",
        metric_value=0.128,
        metric_std=0.004,
        p_value=0.0031,
        confidence_interval=(0.120, 0.136),
        seeds=[42, 123, 456, 789, 1024],
        git_commit="a8b4c2d",
        script_path="scripts/train_surrogate.py",
        raw_output_snippet="Best val MSE: 0.128 +/- 0.004 (p=0.0031)",
    )
    lit = LiteratureEvidence(
        bib_key="Vaswani2017Attention",
        arxiv_id="1706.03762",
        doi="10.5555/3295222.3295349",
        title="Attention Is All You Need",
        supported_section="Section 3.2",
        quote_snippet="An attention function can be described as mapping a query and a set of key-value pairs...",
    )
    claim = PaperClaim(
        claim_id="CLAIM-STAT-01",
        statement="Our architecture achieves 0.128 MSE",
        claim_type=ClaimType.QUANTITATIVE_METRIC,
        paper_section="Results",
        expected_value=0.128,
        tolerance=0.005,
    )

    graph = EvidenceGraph()
    graph.add_claim(claim)
    graph.add_experiment_evidence(exp)
    graph.add_literature_evidence(lit)
    graph.link_claim_to_experiment("CLAIM-STAT-01", "EXP-STAT-01")
    graph.link_claim_to_literature("CLAIM-STAT-01", "Vaswani2017Attention")

    graph.verify_claims()
    assert graph.claims["CLAIM-STAT-01"].evidence_status == EvidenceStatus.VERIFIED

    # Check serialization retains nested data structure correctly
    dumped = graph.model_dump()
    assert dumped["experiments"]["EXP-STAT-01"]["seeds"] == [42, 123, 456, 789, 1024]
    assert dumped["experiments"]["EXP-STAT-01"]["confidence_interval"] == (0.120, 0.136)
    assert dumped["literature"]["Vaswani2017Attention"]["arxiv_id"] == "1706.03762"
