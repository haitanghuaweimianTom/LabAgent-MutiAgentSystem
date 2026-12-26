"""Tests for LabAgent 2.0 Benchmark Infrastructure."""

import json
from pathlib import Path
from benchmarks.registry import default_registry, BenchmarkDomain
from benchmarks.evaluator import BenchmarkEvaluator


def test_benchmark_registry_loading():
    tasks = default_registry.list_tasks()
    assert len(tasks) >= 3

    mcm_tasks = default_registry.list_tasks(domain=BenchmarkDomain.MCM_ICM)
    assert len(mcm_tasks) >= 2
    assert any(t.task_id == "mcm_bike_sharing" for t in mcm_tasks)


def test_evaluator_with_mock_run(tmp_path):
    task = default_registry.get("mcm_bike_sharing")
    assert task is not None

    run_dir = tmp_path / "run_001"
    evidence_dir = run_dir / "evidence"
    reviews_dir = run_dir / "reviews"
    evidence_dir.mkdir(parents=True)
    reviews_dir.mkdir(parents=True)

    # 1. Mock execution output with metric line
    stdout_content = (
        "Optimization finished successfully.\n"
        "total_cost: 1420.5\n"
        "unmet_demand_ratio: 0.04\n"
    )
    ev_data = {
        "returncode": 0,
        "stdout": stdout_content,
        "stderr": "",
        "duration_s": 2.5,
    }
    (evidence_dir / "experiment_run_001.json").write_text(json.dumps(ev_data))

    # 2. Mock review
    rev_data = {"recommendation": "accept", "scores": {"soundness": 4}}
    (reviews_dir / "review.json").write_text(json.dumps(rev_data))

    # 3. Mock paper
    (run_dir / "paper.md").write_text("# Urban Bike Sharing Optimization\n\nFull paper content...")

    evaluator = BenchmarkEvaluator(task)
    report = evaluator.evaluate_run_dir(run_dir)

    assert report.code_execution_success is True
    assert report.runtime_s == 2.5
    assert report.extracted_metrics.get("total_cost") == 1420.5
    assert report.extracted_metrics.get("unmet_demand_ratio") == 0.04
    assert report.bounds_satisfied is True
    assert report.overall_pass is True
    assert report.review_recommendation == "accept"


def test_evaluator_catches_failing_run(tmp_path):
    task = default_registry.get("mcm_bike_sharing")
    run_dir = tmp_path / "run_fail"
    run_dir.mkdir()

    evaluator = BenchmarkEvaluator(task)
    report = evaluator.evaluate_run_dir(run_dir)

    assert report.code_execution_success is False
    assert report.overall_pass is False
