"""Tests for the durable LabAgent runtime control layer."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from labagent_runtime import BudgetConfig, RuntimeSession, BudgetExceeded  # noqa: E402


def _session(tmp_path: Path, **budget) -> RuntimeSession:
    profile = tmp_path / "quick.yaml"
    profile.write_text("name: quick\nsteps: [research, code, writing]\n", encoding="utf-8")
    return RuntimeSession.create(
        tmp_path / "run1", run_id="run1", problem="optimize logistics",
        profile=profile, provider="mock", steps=["research", "code", "writing"],
        budget=BudgetConfig(**budget), repo_root=ROOT,
    )


def test_manifest_and_checkpoint_initialized(tmp_path):
    sess = _session(tmp_path)
    assert sess.manifest.problem_sha256
    assert sess.manifest.profile_sha256
    assert sess.manifest.git_sha
    assert sess.manifest.status == "created"
    assert set(sess.steps) == {"research", "code", "writing"}
    assert all(r.status == "pending" for r in sess.steps.values())
    assert json.loads(sess.manifest_path.read_text())["run_id"] == "run1"


def test_checkpoint_resume_and_output_integrity(tmp_path):
    sess = _session(tmp_path)
    t0 = sess.mark_step_running("research")
    sess.mark_step_done("research", result={"output": "literature review"}, started_at=t0,
                        output_text="literature review", tokens=120)
    results, prior, tokens = RuntimeSession(sess.root).resume_context()
    assert results["research"]["resumed"] is True
    assert prior["research"] == "literature review"
    assert tokens == 120
    assert sess.completed_steps() == ["research"]
    assert sess.ledger.verify()["passed"] is True


def test_artifact_tampering_detected(tmp_path):
    sess = _session(tmp_path)
    target = sess.root / "paper.md"
    target.write_text("original claims", encoding="utf-8")
    sess.ledger.register("paper.md", kind="pipeline_output")
    assert sess.ledger.verify()["passed"] is True
    target.write_text("tampered claims", encoding="utf-8")
    out = sess.ledger.verify()
    assert out["passed"] is False
    assert out["tampered"] == ["paper.md"]


def test_budget_exceeded_raises(tmp_path):
    sess = _session(tmp_path, max_total_tokens=10)
    sess.mark_step_running("research")
    sess.mark_step_done("research", result={}, started_at=sess._run_start, tokens=8)
    with pytest.raises(BudgetExceeded):
        sess.check_budget(step="code", extra_tokens=5)


def test_finalize_writes_reports_and_registers_artifacts(tmp_path):
    sess = _session(tmp_path)
    sess.manifest.status = "running"
    t0 = sess.mark_step_running("research")
    sess.mark_step_done("research", result={"output": "ok"}, started_at=t0,
                        output_text="ok", tokens=50)
    report = sess.finalize(status="completed", audit={"unsupported_claims": 0})
    assert report["totals"]["succeeded"] == 1
    assert report["artifact_integrity"]["passed"] is True
    assert report["evidence_audit"]["unsupported_claims"] == 0
    assert sess.report_md_path.exists()
    assert "# LabAgent Run Report" in sess.report_md_path.read_text(encoding="utf-8")


def test_doctor_returns_checklist():
    out = RuntimeSession.doctor(ROOT)
    assert "checks" in out and isinstance(out["ready"], bool)
    assert any(c["check"] == "python" for c in out["checks"])
