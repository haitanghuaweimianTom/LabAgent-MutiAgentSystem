"""
Unit Tests for Scientific Evidence Guard Plugin
===============================================

Tests the EvidenceGuardPlugin event subscriptions:
- `experiment/result`: metric extraction, ExperimentEvidence registration, drift cascading.
- `step/end` (writing): candidate claim extraction, linking to experiments, verification audit.
- `session/end`: evidence_graph.json serialization, evidence_report.md generation, evidence/summary.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

# Ensure src/ is on python path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import pytest

from labagent.plugin import Context
from src.labagent_evidence_guard.plugin import EvidenceGuardPlugin
from src.models.evidence_registry import (
    ClaimType,
    EvidenceGraph,
    EvidenceStatus,
    ExperimentEvidence,
    PaperClaim,
)


def test_plugin_metadata_and_initial_state():
    """Verify plugin naming convention, injection requirements, and initial graph."""
    plugin = EvidenceGuardPlugin(tolerance=0.05)
    assert plugin.name == "evidence_guard"
    assert plugin.inject == []
    assert plugin.tolerance == 0.05

    graph = plugin.get_graph()
    assert isinstance(graph, EvidenceGraph)
    assert len(graph.claims) == 0
    assert len(graph.experiments) == 0
    assert plugin.verified_count == 0
    assert plugin.drifted_count == 0
    assert plugin.unverified_count == 0
    assert plugin.total_claims == 0


def test_experiment_result_metric_extraction():
    """Verify stdout parsing and ExperimentEvidence registration upon experiment/result."""
    ctx = Context()
    plugin = EvidenceGuardPlugin()
    plugin.setup(ctx)

    events_captured = []
    ctx.on("evidence/updated", lambda p: events_captured.append(p))

    # 1. Successful run with multiple key-value metrics
    stdout_text = (
        "Starting simulation...\n"
        "total_cost: 1250.0\n"
        "accuracy = 0.92\n"
        "Finished with status OK\n"
    )
    ctx.emit("experiment/result", {
        "returncode": 0,
        "experiment_id": "EXP-001",
        "dataset_name": "CitiBike",
        "stdout": stdout_text,
        "seed": 42,
    })

    assert len(events_captured) >= 1
    graph = plugin.get_graph()
    assert len(graph.experiments) >= 1

    # Check that either EXP-001 or EXP-001_total_cost is recorded with metric 1250.0
    exp_metrics = {e.metric_name: e.metric_value for e in graph.experiments.values()}
    assert "total_cost" in exp_metrics
    assert exp_metrics["total_cost"] == 1250.0
    assert "accuracy" in exp_metrics
    assert exp_metrics["accuracy"] == 0.92

    # 2. Failed run (returncode != 0) should be ignored
    ctx.emit("experiment/result", {
        "returncode": 1,
        "experiment_id": "EXP-FAIL",
        "stdout": "error: 999.0\n",
    })
    assert "EXP-FAIL" not in graph.experiments


def test_writing_step_claim_extraction_and_verification():
    """Verify claim extraction from paper text and automated verification against experiments."""
    ctx = Context()
    plugin = EvidenceGuardPlugin(tolerance=0.05)
    plugin.setup(ctx)

    # First register an experiment evidence
    ctx.emit("experiment/result", {
        "returncode": 0,
        "experiment_id": "EXP-042",
        "dataset_name": "CitiBike",
        "stdout": "total_cost: 1250.0\n",
    })

    # Paper text contains candidate claims
    paper_markdown = """
# Dynamic Optimization of Urban Logistics

## Abstract
Urban rebalancing is challenging. Our policy achieves a 12.5% reduction in overall system overhead.

## Results & Analysis
Across CitiBike experiments, the proposed method reduces total_cost to 1250.0.
The model maintains high robustness across various scenarios.
"""
    audits_captured = []
    ctx.on("evidence/audit", lambda p: audits_captured.append(p))

    ctx.emit("step/end", {
        "step": "writing",
        "paper_md": paper_markdown,
    })

    graph = plugin.get_graph()
    assert len(graph.claims) >= 2  # 12.5% claim + total_cost claim

    # Verify that total_cost claim was linked to EXP-042 and verified
    cost_claim = next(
        (c for c in graph.claims.values() if "total_cost" in c.statement.lower()),
        None,
    )
    assert cost_claim is not None
    assert cost_claim.expected_value == 1250.0
    assert "EXP-042" in cost_claim.experiment_refs
    assert cost_claim.evidence_status == EvidenceStatus.VERIFIED

    # Check plugin state reflection
    assert plugin.verified_count >= 1
    assert plugin.total_claims >= 2
    assert len(audits_captured) == 1
    assert audits_captured[0]["verified_count"] >= 1


def test_experiment_update_cascades_drift_detection():
    """Verify that updating an existing experiment cascades drift detection to linked claims."""
    ctx = Context()
    plugin = EvidenceGuardPlugin(tolerance=0.05)
    plugin.setup(ctx)

    # Step 1: Initial experiment run
    ctx.emit("experiment/result", {
        "returncode": 0,
        "experiment_id": "EXP-100",
        "dataset_name": "CitiBike",
        "stdout": "cost: 1000.0\n",
    })

    # Step 2: Paper writing step introduces a claim referencing 1000.0
    ctx.emit("step/end", {
        "step": "writing",
        "paper_md": "## Results\nOur system guarantees cost is 1000.0 under normal operation.",
    })

    graph = plugin.get_graph()
    claim = next(c for c in graph.claims.values() if "cost" in c.statement.lower())
    assert claim.evidence_status == EvidenceStatus.VERIFIED
    assert plugin.drifted_count == 0

    update_events = []
    ctx.on("evidence/updated", lambda p: update_events.append(p))

    # Step 3: Experiment rerun produces a drifted value (1000.0 -> 1300.0, 30% drift > 5% tolerance)
    ctx.emit("experiment/result", {
        "returncode": 0,
        "experiment_id": "EXP-100",
        "dataset_name": "CitiBike",
        "stdout": "cost: 1300.0\n",
    })

    # Check drift detection
    assert claim.evidence_status == EvidenceStatus.DRIFTED
    assert plugin.drifted_count == 1
    assert claim.claim_id in plugin.drifted_claims

    # Check update event details
    assert len(update_events) >= 1
    matching_event = next(e for e in update_events if e["experiment_id"] == "EXP-100")
    assert matching_event["is_update"] is True
    assert claim.claim_id in matching_event["drifted_claims"]


def test_session_end_file_persistence_and_summary_report(tmp_path):
    """Verify that session/end saves evidence_graph.json and evidence_report.md, and emits evidence/summary."""
    out_dir = tmp_path / "evidence_audit"
    ctx = Context()
    plugin = EvidenceGuardPlugin(out_dir=out_dir, tolerance=0.05)
    plugin.setup(ctx)

    summary_events = []
    ctx.on("evidence/summary", lambda p: summary_events.append(p))

    # Register one verified experiment + claim, and one unverified claim
    ctx.emit("experiment/result", {
        "returncode": 0,
        "experiment_id": "EXP-B1",
        "dataset_name": "CitiBike",
        "stdout": "accuracy: 0.95\n",
    })

    paper_md = (
        "## Results\n"
        "The model achieves accuracy of 0.95.\n"
        "In addition, overall user satisfaction improved by 40.0%.\n"
    )
    ctx.emit("step/end", {
        "step": "writing",
        "paper_md": paper_md,
    })

    # Trigger session/end
    ctx.emit("session/end", {"run_id": "run-test-01"})

    # Check emitted summary event
    assert len(summary_events) == 1
    ev = summary_events[0]
    assert ev["total_claims"] >= 2
    assert ev["verified_count"] >= 1
    assert ev["report_path"] == str(out_dir / "evidence_report.md")
    assert ev["graph_path"] == str(out_dir / "evidence_graph.json")

    # Check files created on disk
    graph_file = out_dir / "evidence_graph.json"
    report_file = out_dir / "evidence_report.md"

    assert graph_file.exists()
    assert report_file.exists()

    # Validate JSON deserialization
    restored_graph = EvidenceGraph.from_json(graph_file)
    assert len(restored_graph.claims) >= 2
    assert len(restored_graph.experiments) >= 1

    # Validate Markdown content
    report_text = report_file.read_text(encoding="utf-8")
    assert "# 🔬 科学证据监管与主张核验报告" in report_text
    assert "总主张数 (Total Claims)" in report_text
    assert "已通过核验 (Verified)" in report_text
    assert "无支撑主张率 (Unsupported Claim Rate)" in report_text
    assert "EXP-B1" in report_text


def test_session_end_with_dynamic_out_dir(tmp_path):
    """Verify fallback to payload['out_dir'] when plugin has no default out_dir."""
    dynamic_dir = tmp_path / "dynamic_evidence"
    ctx = Context()
    plugin = EvidenceGuardPlugin(out_dir=None)
    plugin.setup(ctx)

    ctx.emit("experiment/result", {
        "returncode": 0,
        "experiment_id": "EXP-D1",
        "stdout": "total_cost: 500.0\n",
    })
    ctx.emit("session/end", {
        "run_id": "run-dynamic",
        "out_dir": str(dynamic_dir),
    })

    assert (dynamic_dir / "evidence_graph.json").exists()
    assert (dynamic_dir / "evidence_report.md").exists()


def test_json_metrics_and_explicit_payload():
    """Verify parsing single-line JSON metrics and direct payload fields."""
    ctx = Context()
    plugin = EvidenceGuardPlugin()
    plugin.setup(ctx)

    # JSON in stdout
    ctx.emit("experiment/result", {
        "returncode": 0,
        "experiment_id": "EXP-JSON",
        "stdout": 'Log header...\n{"rmse": 0.042, "r2": 0.98}\nLog footer',
    })
    graph = plugin.get_graph()
    metric_names = [e.metric_name for e in graph.experiments.values()]
    assert "rmse" in metric_names or "EXP-JSON_rmse" in graph.experiments
    assert "r2" in metric_names or "EXP-JSON_r2" in graph.experiments


def test_step_end_idempotency():
    """Verify that emitting step/end multiple times does not produce duplicate claims."""
    ctx = Context()
    plugin = EvidenceGuardPlugin()
    plugin.setup(ctx)

    paper_md = "## Results\nOur algorithm reduces latency by 20.5%."

    ctx.emit("step/end", {"step": "writing", "paper_md": paper_md})
    initial_count = len(plugin.get_graph().claims)

    ctx.emit("step/end", {"step": "writing", "paper_md": paper_md})
    assert len(plugin.get_graph().claims) == initial_count


def test_chinese_manuscript_claim_extraction():
    """Verify claim extraction from Chinese academic manuscript text."""
    ctx = Context()
    plugin = EvidenceGuardPlugin(tolerance=0.05)
    plugin.setup(ctx)

    ctx.emit("experiment/result", {
        "returncode": 0,
        "experiment_id": "EXP-ZH",
        "dataset_name": "城市单车数据集",
        "stdout": "total_cost: 880.0\naccuracy: 0.96\n",
    })

    chinese_paper = """
# 城市共享单车调度优化方案

## 摘要
本研究提出了一种自适应分层调度算法。实验结果表明，该算法相较于传统贪心基线将 total_cost 降低至 880.0，且在测试集上的准确率提升了 15.0%。
"""
    ctx.emit("step/end", {
        "step": "writing",
        "paper_md": chinese_paper,
    })

    graph = plugin.get_graph()
    assert len(graph.claims) >= 2
    cost_claim = next((c for c in graph.claims.values() if "880" in c.statement), None)
    assert cost_claim is not None
    assert cost_claim.evidence_status == EvidenceStatus.VERIFIED


def test_custom_tolerance_boundary():
    """Verify that claims drift when actual values deviate beyond custom tolerance."""
    ctx = Context()
    # Strict tolerance: 1%
    strict_plugin = EvidenceGuardPlugin(tolerance=0.01)
    strict_plugin.setup(ctx)

    ctx.emit("experiment/result", {
        "returncode": 0,
        "experiment_id": "EXP-STRICT",
        "stdout": "accuracy: 100.0\n",
    })

    ctx.emit("step/end", {
        "step": "writing",
        "paper_md": "## Results\nModel accuracy is 100.0 under benchmark.",
    })

    assert strict_plugin.verified_count == 1
    assert strict_plugin.drifted_count == 0

    # 2% deviation (102.0 vs 100.0) -> exceeds 1% tolerance
    ctx.emit("experiment/result", {
        "returncode": 0,
        "experiment_id": "EXP-STRICT",
        "stdout": "accuracy: 102.0\n",
    })

    assert strict_plugin.drifted_count == 1
    assert strict_plugin.verified_count == 0

