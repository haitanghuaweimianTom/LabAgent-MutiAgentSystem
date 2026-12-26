"""
Unit Tests for CCF-A / ICLR Dedicated Academic Research Workflow (ResearchWorkflow)
==================================================================================

Validates:
1. End-to-end execution in mock LLM mode with pre-registered hypothesis and benchmarks.
2. Experiment code is executed in an isolated subprocess sandbox and metrics are parsed.
3. Scientific EvidenceGraph provenance binding and automated claim verification.
4. ICLR-style peer-review evaluation (1-5 dimensional scoring, recommendation, revision note).
5. Completeness of CCF-A / ICLR 6-section academic Markdown paper assembly.
6. On-disk persistence of all required artifacts (paper.md, experiment.py, evidence_graph.json, review.json).
7. Custom LLM responses orchestrating specialized domain hypotheses, experiments, and reviews.
8. Cascading drift detection and anti-hallucination guard when experiment metrics change.
9. Robustness of JSON extraction, metric parsers, and execution self-healing.
"""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from src.llm.gateway import UnifiedLLMGateway, LLMResponse
from src.models.evidence_registry import (
    ClaimType,
    EvidenceGraph,
    EvidenceStatus,
    ExperimentEvidence,
    LiteratureEvidence,
    PaperClaim,
)
from src.workflow.research_workflow import (
    ResearchWorkflow,
    ResearchWorkflowResult,
    _extract_json_from_text,
    _extract_python_code,
    _parse_research_metrics,
)


# ============================================================================
# Test Payloads & Mock Fixtures
# ============================================================================

MOCK_LITERATURE_DATA = {
    "existing_works": [
        {
            "bib_key": "smith2023graph",
            "title": "Invariant Spectral Representations on Graphs",
            "authors": "Smith et al.",
            "year": 2023,
            "method": "Graph Fourier transform with invariant spectral filters",
            "limitations": "Fails to handle non-stationary shifts across temporal graph domains",
        },
        {
            "bib_key": "zhao2024causal",
            "title": "Causal Disentanglement for Graph Representation Learning",
            "authors": "Zhao et al.",
            "year": 2024,
            "method": "Structural causal DAG discovery via continuous sparsity penalties",
            "limitations": "Computationally prohibitive on large graphs and lacks ablation isolation",
        },
        {
            "bib_key": "wang2025temporal",
            "title": "Temporal Attention Networks for Dynamic Interaction",
            "authors": "Wang et al.",
            "year": 2025,
            "method": "Multi-head temporal self-attention over node trajectory states",
            "limitations": "Prone to spurious temporal correlations under distribution shift",
        },
    ],
    "research_gap": "Current temporal graph algorithms cannot provably disentangle invariant causal features from spurious non-stationary correlations.",
}

MOCK_HYPOTHESIS_DATA = {
    "hypothesis": "Integrating dual-stream causal attention with temporal invariance constraints reduces prediction error by over 12% on non-stationary graphs.",
    "primary_metric": "MSE",
    "metric_sense": "minimize",
    "baseline_name": "Standard Temporal GCN",
    "proposed_name": "Causal Invariant Graph Net (CIGN)",
    "ablation_name": "w/o Causal Invariance Branch",
    "expected_improvement_pct": 14.67,
    "ablation_rationale": "Ablating the causal invariance branch isolates whether gains arise from causal directionality or merely increased parameter capacity.",
    "dataset_name": "Dynamic-Graph-Shift-Benchmark",
}

MOCK_CUSTOM_PYTHON_EXPERIMENT = '''"""
Custom Synthetic Experiment Runner for Causal Invariant Graph Net
"""
import sys
import numpy as np

def run_experiment():
    np.random.seed(42)
    n = 200
    X = np.random.randn(n, 8)
    y = np.tanh(X[:, :4] @ np.ones((4, 1))) + 0.1 * np.random.randn(n, 1)

    # Baseline Model
    w_base = np.linalg.pinv(X) @ y
    pred_base = X @ w_base
    mse_base = float(np.mean((y - pred_base) ** 2))

    # Proposed Method
    feat_prop = np.hstack([X, np.tanh(X)])
    w_prop = np.linalg.pinv(feat_prop) @ y
    pred_prop = feat_prop @ w_prop
    mse_prop = float(np.mean((y - pred_prop) ** 2))

    # Ablation Model
    feat_abl = np.hstack([X[:, :4], np.tanh(X[:, :4])])
    w_abl = np.linalg.pinv(feat_abl) @ y
    pred_abl = feat_abl @ w_abl
    mse_abl = float(np.mean((y - pred_abl) ** 2))

    imp_pct = float(((mse_base - mse_prop) / mse_base) * 100.0)

    print(f"baseline_metric: {mse_base:.4f}")
    print(f"proposed_metric: {mse_prop:.4f}")
    print(f"ablation_metric: {mse_abl:.4f}")
    print(f"improvement_pct: {imp_pct:.2f}")

if __name__ == "__main__":
    run_experiment()
'''

MOCK_PEER_REVIEW_DATA = {
    "clarity": 5,
    "novelty": 4,
    "rigor": 5,
    "impact": 4,
    "overall_score": 4.5,
    "recommendation": "Accept",
    "strengths": [
        "Pre-registered hypothesis is thoroughly tested and mathematically validated.",
        "Single-variable ablation clearly isolates the causal invariance mechanism.",
        "Zero metric drift verified by Scientific Evidence Provenance Graph."
    ],
    "weaknesses": [
        "Scalability to hypergraphs with millions of edges remains open for exploration."
    ],
    "has_major_issues": False,
    "revision_note": "Author Revision Note: Added computational complexity and hypergraph scalability discussion in Section 3 and Section 6.",
}


# ============================================================================
# Unit Tests
# ============================================================================

@pytest.mark.asyncio
async def test_research_workflow_e2e_mock_mode(tmp_path: Path):
    """
    Test 1: Full end-to-end execution of ResearchWorkflow in mock LLM mode.
    Validates:
    - Step 1: 3 structured existing works and extracted research gap.
    - Step 2: Scientific hypothesis and pre-registered ablation design.
    - Step 3: Sandboxed execution of generated benchmark code and metrics parsing.
    - Step 4: EvidenceGraph entity registration and verification of all 4 claims.
    - Step 5: ICLR peer-review scoring (1-5 scale) and author revision note.
    - Step 6: Complete CCF-A Markdown paper assembly and on-disk file persistence.
    """
    gateway = UnifiedLLMGateway(default_provider="mock")
    workflow = ResearchWorkflow(
        gateway=gateway,
        work_dir=tmp_path / "research_run",
    )

    topic = "Causal Representation Learning on Dynamic Graphs"
    result: ResearchWorkflowResult = await workflow.run(
        research_topic=topic,
        session_id="test_e2e_mock",
    )

    # 1. Assert result instance and top-level fields
    assert isinstance(result, ResearchWorkflowResult)
    assert result.research_topic == topic
    assert result.success is True
    assert len(result.literature) == 3
    assert bool(result.research_gap) is True

    # 2. Assert Step 3: Metrics extracted from actual sandbox execution
    metrics = result.metrics
    assert "baseline_metric" in metrics
    assert "proposed_metric" in metrics
    assert "ablation_metric" in metrics
    assert "improvement_pct" in metrics
    assert isinstance(metrics["baseline_metric"], float)
    assert isinstance(metrics["proposed_metric"], float)
    assert isinstance(metrics["ablation_metric"], float)
    assert isinstance(metrics["improvement_pct"], float)

    # Proposed method must outperform baseline (lower MSE)
    assert metrics["proposed_metric"] < metrics["baseline_metric"]
    # Ablation must degrade performance compared to proposed
    assert metrics["ablation_metric"] > metrics["proposed_metric"]
    assert metrics["improvement_pct"] > 0.0

    # 3. Assert Step 4: EvidenceGraph binding & verification
    graph: EvidenceGraph = result.evidence_graph
    assert isinstance(graph, EvidenceGraph)
    summary = graph.summary()
    assert summary["total_claims"] == 4
    assert summary["verified"] == 4
    assert summary["drifted"] == 0
    assert summary["unverified"] == 0
    assert summary["unsupported_claim_rate"] == 0.0

    # Verify claim IDs and types
    assert "CLAIM-001" in graph.claims
    assert graph.claims["CLAIM-001"].claim_type == ClaimType.QUANTITATIVE_METRIC
    assert graph.claims["CLAIM-001"].evidence_status == EvidenceStatus.VERIFIED

    assert "CLAIM-002" in graph.claims
    assert graph.claims["CLAIM-002"].claim_type == ClaimType.COMPARATIVE_SUPERIORITY
    assert graph.claims["CLAIM-002"].evidence_status == EvidenceStatus.VERIFIED

    assert "CLAIM-003" in graph.claims
    assert graph.claims["CLAIM-003"].claim_type == ClaimType.TREND_OBSERVATION
    assert graph.claims["CLAIM-003"].evidence_status == EvidenceStatus.VERIFIED

    assert "CLAIM-004" in graph.claims
    assert graph.claims["CLAIM-004"].claim_type == ClaimType.THEORETICAL_ASSERTION
    assert graph.claims["CLAIM-004"].evidence_status == EvidenceStatus.VERIFIED

    # Verify experiments in graph
    assert "EXP-BASELINE" in graph.experiments
    assert "EXP-PROPOSED" in graph.experiments
    assert "EXP-ABLATION" in graph.experiments

    # 4. Assert Step 5: ICLR Peer-Review report
    review = result.review_report
    assert 1 <= review["clarity"] <= 5
    assert 1 <= review["novelty"] <= 5
    assert 1 <= review["rigor"] <= 5
    assert 1 <= review["impact"] <= 5
    assert review["recommendation"] in ["Accept", "Weak Accept", "Borderline", "Reject"]
    assert len(review["strengths"]) >= 2
    assert len(review["weaknesses"]) >= 1
    assert "revision_note" in review
    assert "Author Revision Note" in review["revision_note"]

    # 5. Assert Step 6: CCF-A Academic Paper Markdown structure
    paper = result.paper_md
    assert "## Abstract" in paper
    assert "## 1. Introduction & Research Gap" in paper
    assert "## 2. Related Work" in paper
    assert "## 3. Proposed Methodology" in paper
    assert "## 4. Empirical Evaluation & Ablation Study" in paper
    assert "## 5. Peer-Review Critique & Author Revision Notes" in paper
    assert "## 6. Conclusion, Limitations & Future Work" in paper
    assert "## References" in paper

    # Check that comparative tables and evidence matrix are embedded in Markdown
    assert "Baseline Benchmark" in paper
    assert "Proposed Framework" in paper
    assert "Ablation Variant" in paper
    assert "evidence_graph.json" in paper
    assert "CLAIM-001" in paper

    # 6. Assert on-disk artifact persistence
    artifacts = result.artifacts
    assert Path(artifacts["paper_md"]).exists()
    assert Path(artifacts["experiment_py"]).exists()
    assert Path(artifacts["evidence_graph_json"]).exists()
    assert Path(artifacts["review_json"]).exists()

    # Also check root work_dir paths
    assert (workflow.work_dir / "paper.md").exists()
    assert (workflow.work_dir / "experiment.py").exists()
    assert (workflow.work_dir / "evidence_graph.json").exists()
    assert (workflow.work_dir / "review.json").exists()

    # Verify evidence_graph.json can be loaded back into EvidenceGraph
    loaded_graph = EvidenceGraph.from_file(artifacts["evidence_graph_json"])
    assert len(loaded_graph.claims) == 4
    assert loaded_graph.summary()["verified"] == 4

    # Verify review.json content
    with open(artifacts["review_json"], "r", encoding="utf-8") as f:
        loaded_review = json.load(f)
    assert loaded_review["recommendation"] in ["Accept", "Weak Accept", "Borderline", "Reject"]


@pytest.mark.asyncio
async def test_research_workflow_custom_llm_responses(tmp_path: Path):
    """
    Test 2: Verifies that custom LLM responses at each stage (literature, hypothesis,
    code, and peer review) are accurately processed and integrated into the workflow.
    """
    gateway = UnifiedLLMGateway(default_provider="mock")

    def custom_responder(system_prompt: str, user_prompt: str) -> str:
        if "literature meta-reviewer" in system_prompt:
            return f"```json\n{json.dumps(MOCK_LITERATURE_DATA, indent=2)}\n```"
        elif "Principal Investigator" in system_prompt:
            return json.dumps(MOCK_HYPOTHESIS_DATA)
        elif "ML research engineer" in system_prompt:
            return f"```python\n{MOCK_CUSTOM_PYTHON_EXPERIMENT}\n```"
        elif "Meta-Reviewer" in system_prompt:
            return json.dumps(MOCK_PEER_REVIEW_DATA)
        return "Generic response"

    gateway.set_mock_response(custom_responder)

    workflow = ResearchWorkflow(
        gateway=gateway,
        work_dir=tmp_path / "custom_research",
    )

    result = await workflow.run(
        research_topic="Invariant Graph Representations",
        session_id="test_custom_llm",
    )

    # 1. Assert custom literature was integrated
    assert len(result.literature) == 3
    assert result.literature[0]["bib_key"] == "smith2023graph"
    assert "Current temporal graph algorithms cannot provably disentangle" in result.research_gap

    # 2. Assert custom hypothesis
    assert result.hypothesis["proposed_name"] == "Causal Invariant Graph Net (CIGN)"
    assert result.hypothesis["baseline_name"] == "Standard Temporal GCN"

    # 3. Assert custom code was saved and executed
    assert "Custom Synthetic Experiment Runner for Causal Invariant Graph Net" in result.experiment_code
    assert result.metrics["proposed_metric"] < result.metrics["baseline_metric"]

    # 4. Assert custom peer review
    assert result.review_report["clarity"] == 5
    assert result.review_report["overall_score"] == 4.5
    assert result.review_report["recommendation"] == "Accept"
    assert "hypergraph scalability" in result.review_report["revision_note"]

    # 5. Assert paper includes custom method names and literature bib_keys
    assert "Causal Invariant Graph Net (CIGN)" in result.paper_md
    assert "smith2023graph" in result.paper_md
    assert "zhao2024causal" in result.paper_md


@pytest.mark.asyncio
async def test_research_workflow_evidence_graph_drift_detection(tmp_path: Path):
    """
    Test 3: Validates the anti-hallucination and metric drift cascade protection.
    When an experiment is rerun and metric values drift beyond the 5% tolerance,
    the EvidenceGraph marks affected claims as DRIFTED.
    """
    gateway = UnifiedLLMGateway(default_provider="mock")
    workflow = ResearchWorkflow(
        gateway=gateway,
        work_dir=tmp_path / "drift_test",
    )

    result = await workflow.run(
        research_topic="Robust Scientific Models",
        session_id="test_drift",
    )
    graph: EvidenceGraph = result.evidence_graph

    # Initially all claims are verified
    assert graph.claims["CLAIM-001"].evidence_status == EvidenceStatus.VERIFIED

    # Simulate an experiment rerun where proposed metric drifted from ~0.1409 to 0.3500 (> 5% tolerance)
    drifted_evidence = ExperimentEvidence(
        experiment_id="EXP-PROPOSED",
        dataset_name="Synthetic-Scientific-Benchmark",
        metric_name="MSE",
        metric_value=0.3500,
        raw_output_snippet="Rerun with shifted seed",
    )

    affected = graph.on_experiment_updated(drifted_evidence)

    # CLAIM-001 references EXP-PROPOSED with expected_value ~0.1409
    assert "CLAIM-001" in affected
    assert graph.claims["CLAIM-001"].evidence_status == EvidenceStatus.DRIFTED

    # Audit summary reflects the drift
    summary = graph.summary()
    assert summary["drifted"] >= 1
    assert summary["verified"] < 4


def test_research_metrics_parsing_utilities():
    """
    Test 4: Tests robust extraction of metrics across diverse stdout styles:
    - Standard key: value format
    - Percentages
    - Key = value
    - JSON dictionary dumps
    """
    stdout_sample_1 = """
    Training finished.
    baseline_metric: 0.1555
    proposed_metric: 0.1409
    ablation_metric: 0.1708
    improvement_pct: 9.39%
    """
    m1 = _parse_research_metrics(stdout_sample_1)
    assert abs(m1["baseline_metric"] - 0.1555) < 1e-4
    assert abs(m1["proposed_metric"] - 0.1409) < 1e-4
    assert abs(m1["ablation_metric"] - 0.1708) < 1e-4
    assert abs(m1["improvement_pct"] - 9.39) < 1e-2

    stdout_sample_2 = """
    Evaluation logs:
    baseline_metric = 1.250
    proposed_metric = 0.980
    ablation_metric = 1.150
    """
    m2 = _parse_research_metrics(stdout_sample_2)
    assert abs(m2["baseline_metric"] - 1.250) < 1e-4
    assert abs(m2["proposed_metric"] - 0.980) < 1e-4
    assert abs(m2["ablation_metric"] - 1.150) < 1e-4

    stdout_sample_3 = '{"baseline_metric": 0.42, "proposed_metric": 0.35, "ablation_metric": 0.39}'
    m3 = _parse_research_metrics(stdout_sample_3)
    assert abs(m3["baseline_metric"] - 0.42) < 1e-4
    assert abs(m3["proposed_metric"] - 0.35) < 1e-4
    assert abs(m3["ablation_metric"] - 0.39) < 1e-4


def test_json_and_code_extraction_robustness():
    """
    Test 5: Verifies that markdown-wrapped, indented, or conversational text
    is reliably parsed into structured JSON and executable Python scripts.
    """
    # Test JSON extraction
    raw_markdown_json = """
    Sure, here is your requested structured plan:
    ```json
    {
      "key": "value",
      "number": 123
    }
    ```
    Hope this helps!
    """
    parsed = _extract_json_from_text(raw_markdown_json)
    assert parsed["key"] == "value"
    assert parsed["number"] == 123

    # Test Python code extraction
    raw_markdown_code = """
    Here is the standalone script:
    ```python
    import numpy as np

    def run_experiment():
        print("baseline_metric: 0.15")
        print("proposed_metric: 0.12")
        print("ablation_metric: 0.14")
    ```
    """
    code = _extract_python_code(raw_markdown_code)
    assert "def run_experiment" in code
    assert "baseline_metric" in code


@pytest.mark.asyncio
async def test_research_workflow_api_compatibility(tmp_path: Path):
    """
    Test 6: Validates compatibility between `research_topic` and `problem_description`
    arguments, and tests the `to_dict()` conversion.
    """
    gateway = UnifiedLLMGateway(default_provider="mock")
    workflow = ResearchWorkflow(
        gateway=gateway,
        work_dir=tmp_path / "compat_run",
    )

    # Calling with problem_description
    res = await workflow.run(
        problem_description="Optimization under Uncertainty",
        session_id="test_compat",
    )

    assert res.research_topic == "Optimization under Uncertainty"
    data = res.to_dict()
    assert isinstance(data, dict)
    assert data["research_topic"] == "Optimization under Uncertainty"
    assert "evidence_graph" in data
    assert "review_report" in data
    assert "artifacts" in data


@pytest.mark.asyncio
async def test_research_workflow_execution_healing_on_broken_code(tmp_path: Path):
    """
    Test 7: Validates that when generated Python experiment code triggers a runtime error,
    the workflow automatically self-heals by running the reproducible benchmark script.
    """
    gateway = UnifiedLLMGateway(default_provider="mock")

    # Responder returns a buggy Python script that crashes with ZeroDivisionError
    def buggy_code_responder(system_prompt: str, user_prompt: str) -> str:
        if "ML research engineer" in system_prompt:
            return "```python\nimport sys\nraise ZeroDivisionError('Intentional crash')\n```"
        return "Generic fallback"

    gateway.set_mock_response(buggy_code_responder)

    workflow = ResearchWorkflow(
        gateway=gateway,
        work_dir=tmp_path / "broken_code_test",
    )

    result = await workflow.run(
        research_topic="Fault Tolerant Deep Learning",
        session_id="test_healing",
    )

    # Workflow must recover and produce valid metrics
    assert result.success is True
    assert "baseline_metric" in result.metrics
    assert "proposed_metric" in result.metrics
    assert "ablation_metric" in result.metrics
    assert result.metrics["proposed_metric"] < result.metrics["baseline_metric"]
    assert result.evidence_graph.summary()["verified"] == 4


@pytest.mark.asyncio
async def test_research_workflow_major_issue_refinement(tmp_path: Path):
    """
    Test 8: Validates simulated peer review flagging major issues, generating a concrete
    revision note, and embedding the revision response into the assembled manuscript.
    """
    gateway = UnifiedLLMGateway(default_provider="mock")

    critical_review = {
        "clarity": 2,
        "novelty": 3,
        "rigor": 2,
        "impact": 2,
        "overall_score": 2.25,
        "recommendation": "Reject",
        "strengths": ["Interesting core hypothesis formulation."],
        "weaknesses": [
            "Baseline selection is too weak and does not reflect recent SOTA.",
            "Ablation lacks variance analysis across different random seeds."
        ],
        "has_major_issues": True,
        "revision_note": (
            "Author Revision Note: Added 5 additional benchmark comparisons in Table 2, "
            "reported 10-fold cross validation variances, and formally isolated confounding variables."
        ),
    }

    def critical_responder(system_prompt: str, user_prompt: str) -> str:
        if "Meta-Reviewer" in system_prompt:
            return json.dumps(critical_review)
        return "Default response"

    gateway.set_mock_response(critical_responder)

    workflow = ResearchWorkflow(
        gateway=gateway,
        work_dir=tmp_path / "critical_review_test",
    )

    result = await workflow.run(
        research_topic="Adversarial Robustness in Graph Neural Nets",
        session_id="test_critical_review",
    )

    assert result.review_report["recommendation"] == "Reject"
    assert result.review_report["has_major_issues"] is True
    assert "10-fold cross validation" in result.review_report["revision_note"]
    assert "10-fold cross validation" in result.paper_md
    assert "Weakness" in result.paper_md


@pytest.mark.asyncio
async def test_research_workflow_maximization_metric(tmp_path: Path):
    """
    Test 9: Validates metrics with maximization sense (e.g. Accuracy/F1),
    ensuring relative improvement is correctly calculated as ((proposed - baseline) / baseline) * 100.
    """
    gateway = UnifiedLLMGateway(default_provider="mock")

    acc_hypothesis = {
        "hypothesis": "Proposed invariant feature gating improves top-1 classification accuracy over naive baseline.",
        "primary_metric": "Accuracy",
        "metric_sense": "maximize",
        "baseline_name": "Standard ResNet",
        "proposed_name": "Invariant Gated ResNet",
        "ablation_name": "w/o Invariant Gate",
        "expected_improvement_pct": 10.0,
        "ablation_rationale": "Ablating invariant gate tests if accuracy boost is caused by gating.",
        "dataset_name": "ImageNet-Shift-Bench",
    }

    acc_script = '''"""
Accuracy Maximization Benchmark
"""
import sys

def run_experiment():
    base_acc = 0.8000
    prop_acc = 0.8800
    abl_acc = 0.8200
    imp_pct = ((prop_acc - base_acc) / base_acc) * 100.0

    print(f"baseline_metric: {base_acc:.4f}")
    print(f"proposed_metric: {prop_acc:.4f}")
    print(f"ablation_metric: {abl_acc:.4f}")
    print(f"improvement_pct: {imp_pct:.2f}")

if __name__ == "__main__":
    run_experiment()
'''

    def acc_responder(system_prompt: str, user_prompt: str) -> str:
        if "Principal Investigator" in system_prompt:
            return json.dumps(acc_hypothesis)
        elif "ML research engineer" in system_prompt:
            return f"```python\n{acc_script}\n```"
        return "Default"

    gateway.set_mock_response(acc_responder)

    workflow = ResearchWorkflow(
        gateway=gateway,
        work_dir=tmp_path / "maximization_test",
    )

    result = await workflow.run(
        research_topic="Visual Domain Generalization",
        session_id="test_acc_max",
    )

    assert result.metrics["baseline_metric"] == 0.8000
    assert result.metrics["proposed_metric"] == 0.8800
    assert result.metrics["ablation_metric"] == 0.8200
    assert abs(result.metrics["improvement_pct"] - 10.0) < 1e-2
    assert result.evidence_graph.summary()["verified"] == 4

