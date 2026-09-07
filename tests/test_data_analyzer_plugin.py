"""Tests for labagent_data_analyzer plugin."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin import Context


def test_analyzer_picks_numbers_from_stdout():
    from labagent.plugin.context import Context
    from labagent_data_analyzer.plugin import DataAnalyzerPlugin
    captured = []
    ctx = Context()
    p = DataAnalyzerPlugin()
    p.setup(ctx)
    ctx.on("analysis/result", lambda r: captured.append(r))
    stdout = (
        "stations: 30\n"
        "total_cost: 123.45\n"
        "avg_wait: 5.6\n"
        "vehicle_wear: 0.42\n"
        "p95_wait: 12.3\n"
    )
    ctx.emit("experiment/result", {
        "step": "code",
        "run_id": "r1",
        "returncode": 0,
        "stdout": stdout,
    })
    assert len(captured) == 1
    # The event now has groups (list of {label, metrics})
    groups = captured[0]["groups"]
    assert len(groups) == 1
    nums = groups[0]["metrics"]
    assert nums["total_cost"] == 123.45
    assert nums["avg_wait"] == 5.6
    assert nums["vehicle_wear"] == 0.42
    assert nums["stations"] == 30


def test_analyzer_handles_failed_runs():
    from labagent.plugin.context import Context
    from labagent_data_analyzer.plugin import DataAnalyzerPlugin
    captured = []
    ctx = Context()
    p = DataAnalyzerPlugin()
    p.setup(ctx)
    ctx.on("analysis/result", lambda r: captured.append(r))
    ctx.emit("experiment/result", {
        "step": "code", "run_id": "r1", "returncode": 1,
        "stderr": "boom", "stdout": "",
    })
    assert captured == []  # ignored


def test_analyzer_collects_multiple_runs_into_table():
    from labagent.plugin.context import Context
    from labagent_data_analyzer.plugin import DataAnalyzerPlugin
    captured = []
    ctx = Context()
    p = DataAnalyzerPlugin(out_dir=Path("/tmp/_da"))
    p.setup(ctx)
    ctx.on("analysis/result", lambda r: captured.append(r))
    # Run 1: baseline
    ctx.emit("experiment/result", {
        "step": "code", "run_id": "baseline", "returncode": 0,
        "stdout": "total_cost: 100\navg_wait: 10\n",
    })
    # Run 2: improved
    ctx.emit("experiment/result", {
        "step": "code", "run_id": "proposed", "returncode": 0,
        "stdout": "total_cost: 80\navg_wait: 7\n",
    })
    assert len(captured) == 2
    p2 = DataAnalyzerPlugin()
    p2.collected = p.collected
    table = p2.build_table()
    assert "baseline" in table
    assert "proposed" in table
    # improvement r2 vs r1
    assert "%" in table  # has improvement percent
    assert "-20" in table or "-30" in table


def test_analyzer_splits_baseline_and_proposed_blocks():
    """A single stdout can have 'Baseline' and 'Proposed' sections
    with their own metrics. They should be parsed as TWO separate runs."""
    from labagent_data_analyzer.plugin import _parse_metric_groups
    stdout = (
        "===== Baseline (greedy) =====\n"
        "total_cost: 100\n"
        "avg_wait: 10\n"
        "===== Proposed (our method) =====\n"
        "total_cost: 80\n"
        "avg_wait: 7\n"
    )
    groups = _parse_metric_groups(stdout)
    assert len(groups) == 2
    labels = {g["label"] for g in groups}
    assert "baseline" in labels
    assert "proposed" in labels
    baseline = next(g for g in groups if g["label"] == "baseline")
    proposed = next(g for g in groups if g["label"] == "proposed")
    assert baseline["metrics"]["total_cost"] == 100
    assert proposed["metrics"]["total_cost"] == 80


def test_analyzer_table_with_baseline_and_proposed():
    """The build_table should show 2 rows with proper improvement column."""
    from labagent.plugin.context import Context
    from labagent_data_analyzer.plugin import DataAnalyzerPlugin
    p = DataAnalyzerPlugin()
    p.collected = [
        {"run_id": "baseline", "metrics": {"total_cost": 100.0, "avg_wait": 10.0}},
        {"run_id": "proposed", "metrics": {"total_cost": 80.0, "avg_wait": 7.0}},
    ]
    table = p.build_table()
    assert "baseline" in table
    assert "proposed" in table
    assert "-20" in table  # cost improvement
    assert "-30" in table  # wait improvement


def test_analyzer_generates_results_markdown():
    """Given raw numbers from multiple runs, produce a Results section."""
    from labagent_data_analyzer.plugin import DataAnalyzerPlugin
    p = DataAnalyzerPlugin()
    p.collected = [
        {"run_id": "baseline", "metrics": {"total_cost": 100.0, "avg_wait": 10.0}},
        {"run_id": "proposed", "metrics": {"total_cost": 80.0, "avg_wait": 7.0}},
    ]
    md = p.build_results_md()
    assert "Results" in md or "结果" in md
    assert "baseline" in md
    assert "proposed" in md
    assert "100" in md and "80" in md
    assert "20" in md or "-20" in md  # 20% improvement
