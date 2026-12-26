"""Benchmark Evaluator for LabAgent 2.0.

Computes system-level KPIs (Execution Success, Mathematical Bounds,
Evidence Completeness, Review Resolution) for any benchmark run.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from benchmarks.registry import BenchmarkTask, default_registry


@dataclass
class EvaluationReport:
    task_id: str
    run_id: str
    code_execution_success: bool
    runtime_s: float
    extracted_metrics: Dict[str, float] = field(default_factory=dict)
    bounds_satisfied: bool = True
    evidence_registered: bool = False
    review_recommendation: Optional[str] = None
    overall_pass: bool = False
    details: Dict[str, Any] = field(default_factory=dict)


class BenchmarkEvaluator:
    """Evaluates run outputs against the specification of a BenchmarkTask."""

    def __init__(self, task: BenchmarkTask) -> None:
        self.task = task

    def evaluate_run_dir(self, run_dir: Path | str) -> EvaluationReport:
        rdir = Path(run_dir)
        run_id = rdir.name

        # 1. Check code execution evidence
        evidence_file = rdir / "evidence" / f"experiment_{run_id}.json"
        legacy_evidence = rdir / "evidence" / "experiment_0.json"
        
        target_ev = None
        if evidence_file.exists():
            target_ev = evidence_file
        elif legacy_evidence.exists():
            target_ev = legacy_evidence
        else:
            # check any json in evidence
            jsons = list((rdir / "evidence").glob("*.json"))
            if jsons:
                target_ev = jsons[0]

        exec_success = False
        duration = 0.0
        metrics: Dict[str, float] = {}

        if target_ev and target_ev.exists():
            try:
                data = json.loads(target_ev.read_text(encoding="utf-8"))
                exec_success = (data.get("returncode") == 0)
                duration = float(data.get("duration_s", 0.0))
                # Attempt to extract metric lines from stdout
                stdout = data.get("stdout", "")
                for line in stdout.splitlines():
                    if ":" in line:
                        parts = line.split(":", 1)
                        k = parts[0].strip()
                        try:
                            v = float(parts[1].strip().split()[0])
                            metrics[k] = v
                        except (ValueError, IndexError):
                            pass
            except Exception as e:
                exec_success = False

        # 2. Check metric bounds
        bounds_ok = True
        if self.task.ground_truth_bounds and metrics:
            for k, (low, high) in self.task.ground_truth_bounds.items():
                if k in metrics:
                    val = metrics[k]
                    if not (low <= val <= high):
                        bounds_ok = False
                        break

        # 3. Check review outcome
        rev_dir = rdir / "reviews"
        rec = None
        if rev_dir.exists():
            rev_files = list(rev_dir.glob("*.json"))
            if rev_files:
                try:
                    rdata = json.loads(rev_files[-1].read_text(encoding="utf-8"))
                    rec = rdata.get("recommendation")
                except Exception:
                    pass

        # 4. Check paper existence
        paper_file = rdir / "paper.md"
        paper_exists = paper_file.exists() and paper_file.stat().st_size > 20

        overall = exec_success and paper_exists and bounds_ok

        return EvaluationReport(
            task_id=self.task.task_id,
            run_id=run_id,
            code_execution_success=exec_success,
            runtime_s=duration,
            extracted_metrics=metrics,
            bounds_satisfied=bounds_ok,
            evidence_registered=bool(metrics),
            review_recommendation=rec,
            overall_pass=overall,
            details={
                "paper_exists": paper_exists,
                "evidence_path": str(target_ev) if target_ev else None,
            },
        )
