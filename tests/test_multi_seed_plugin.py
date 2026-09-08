"""Tests for labagent_multi_seed plugin."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin import Context


# --- stats.py tests ---

def test_compute_stats_basic():
    from labagent_multi_seed.stats import compute_stats
    s = compute_stats([10.0, 12.0, 14.0])
    assert s["n"] == 3
    assert abs(s["mean"] - 12.0) < 0.001
    assert s["std"] > 0
    assert s["ci_95_low"] < s["mean"] < s["ci_95_high"]


def test_compute_stats_single():
    from labagent_multi_seed.stats import compute_stats
    s = compute_stats([5.0])
    assert s["n"] == 1
    assert s["mean"] == 5.0
    assert s["std"] == 0


def test_compute_stats_empty():
    from labagent_multi_seed.stats import compute_stats
    s = compute_stats([])
    assert s["n"] == 0
    assert s["mean"] == 0


def test_compute_p_value_different():
    from labagent_multi_seed.stats import compute_p_value
    p = compute_p_value([10.0, 11.0, 12.0], [20.0, 21.0, 22.0])
    assert p["n_baseline"] == 3
    assert p["n_proposed"] == 3
    assert p["mean_diff"] > 0
    assert p["effect_size"] > 0


def test_compute_p_value_similar():
    from labagent_multi_seed.stats import compute_p_value
    p = compute_p_value([10.0, 10.0, 10.0], [10.0, 10.0, 10.0])
    assert p["t_stat"] == 0
    assert p["p_value"] == 1.0
    assert not p["significant"]


def test_compute_p_value_insufficient():
    from labagent_multi_seed.stats import compute_p_value
    p = compute_p_value([10.0], [20.0])
    assert p["n_baseline"] == 1
    assert p["p_value"] == 1.0


def test_format_comparison_table():
    from labagent_multi_seed.stats import format_comparison_table
    b = {"mean": 10.0, "std": 1.0}
    pp = {"mean": 8.0, "std": 0.5}
    pr = {"mean_diff": -2.0, "p_value": 0.03, "significant": True}
    row = format_comparison_table(b, pp, pr, "total_cost")
    assert "total_cost" in row
    assert "10.0" in row
    assert "8.0" in row
    assert "✓" in row


# --- plugin.py tests ---

def test_multi_seed_injects_seed():
    from labagent_multi_seed.plugin import _inject_seed
    code = "import numpy as np\nprint(np.random.rand())"
    result = _inject_seed(code, 42)
    assert "seed(42)" in result
    assert "import numpy as np" in result


def test_multi_seed_emits_events(tmp_path):
    from labagent_multi_seed.plugin import MultiSeedPlugin
    captured = []
    ctx = Context()
    p = MultiSeedPlugin(n_seeds=2, seeds=[42, 99])
    p.setup(ctx)
    ctx.on("experiment/result", lambda r: captured.append(r))
    # Emit a successful code step with code that runs
    ctx.emit("step/end", {
        "step": "code",
        "run_id": "test1",
        "result": {
            "output": "```python\nimport random; random.seed(0); print(f'metric_a: {random.random():.4f}')\n```",
            "returncode": 0,
            "processed": {"code": "import random; random.seed(0); print(f'metric_a: {random.random():.4f}')"},
        },
    })
    # Should emit 2 experiment/result events (one per seed)
    assert len(captured) == 2
    assert captured[0]["seed"] == 42
    assert captured[1]["seed"] == 99
    # Both should have run_id "test1"
    assert captured[0]["run_id"] == "test1"
    assert captured[1]["run_id"] == "test1"


def test_multi_seed_skips_failed_code():
    from labagent_multi_seed.plugin import MultiSeedPlugin
    captured = []
    ctx = Context()
    p = MultiSeedPlugin(n_seeds=2)
    p.setup(ctx)
    ctx.on("experiment/result", lambda r: captured.append(r))
    # Emit a FAILED code step
    ctx.emit("step/end", {
        "step": "code",
        "run_id": "test2",
        "result": {
            "output": "",
            "returncode": 1,
            "processed": {},
        },
    })
    # Should NOT emit any experiment/result events
    assert len(captured) == 0


def test_multi_seed_skips_non_code_step():
    from labagent_multi_seed.plugin import MultiSeedPlugin
    captured = []
    ctx = Context()
    p = MultiSeedPlugin(n_seeds=2)
    p.setup(ctx)
    ctx.on("experiment/result", lambda r: captured.append(r))
    # Emit a writing step
    ctx.emit("step/end", {
        "step": "writing",
        "run_id": "test3",
        "result": {"output": "some text", "returncode": 0},
    })
    assert len(captured) == 0
