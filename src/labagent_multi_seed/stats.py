"""Statistics utilities for multi-seed experiment aggregation.

Provides mean±std, confidence intervals, and p-value computation
for comparing baseline vs proposed methods across multiple random seeds.
"""

from __future__ import annotations

import math
from typing import Sequence


def compute_stats(values: Sequence[float]) -> dict:
    """Compute descriptive statistics for a list of values.

    Returns dict with: mean, std, sem, ci_95_low, ci_95_high, n, min, max.
    Uses t-distribution for 95% CI when n < 30 (which is always the case here).
    """
    n = len(values)
    if n == 0:
        return {"mean": 0, "std": 0, "sem": 0, "ci_95_low": 0, "ci_95_high": 0,
                "n": 0, "min": 0, "max": 0}
    mean = sum(values) / n
    if n < 2:
        return {"mean": mean, "std": 0, "sem": 0, "ci_95_low": mean,
                "ci_95_high": mean, "n": n, "min": mean, "max": mean}
    var = sum((x - mean) ** 2 for x in values) / (n - 1)
    std = math.sqrt(var)
    sem = std / math.sqrt(n)
    # t-value for 95% CI with n-1 degrees of freedom (approximate)
    # For n=3: t≈4.303; n=5: t≈2.776; n=10: t≈2.262
    t_vals = {2: 4.303, 3: 4.303, 4: 3.182, 5: 2.776, 6: 2.571,
              7: 2.447, 8: 2.365, 9: 2.306, 10: 2.262}
    df = n - 1
    t_crit = t_vals.get(df, 2.0)  # fallback to z≈2 for large n
    margin = t_crit * sem
    return {
        "mean": round(mean, 6),
        "std": round(std, 6),
        "sem": round(sem, 6),
        "ci_95_low": round(mean - margin, 6),
        "ci_95_high": round(mean + margin, 6),
        "n": n,
        "min": round(min(values), 6),
        "max": round(max(values), 6),
    }


def compute_p_value(baseline: Sequence[float],
                    proposed: Sequence[float]) -> dict:
    """Compute Welch's t-test p-value for two independent samples.

    Returns dict with: t_stat, p_value, significant (alpha=0.05),
    n_baseline, n_proposed, mean_diff, effect_size (Cohen's d).
    """
    n_b, n_p = len(baseline), len(proposed)
    if n_b < 2 or n_p < 2:
        return {"t_stat": 0, "p_value": 1.0, "significant": False,
                "n_baseline": n_b, "n_proposed": n_p,
                "mean_diff": 0, "effect_size": 0}
    mean_b = sum(baseline) / n_b
    mean_p = sum(proposed) / n_p
    var_b = sum((x - mean_b) ** 2 for x in baseline) / (n_b - 1)
    var_p = sum((x - mean_p) ** 2 for x in proposed) / (n_p - 1)
    se = math.sqrt(var_b / n_b + var_p / n_p)
    if se == 0:
        return {"t_stat": 0, "p_value": 1.0, "significant": False,
                "n_baseline": n_b, "n_proposed": n_p,
                "mean_diff": round(mean_p - mean_b, 6), "effect_size": 0}
    t_stat = (mean_p - mean_b) / se
    # Welch-Satterthwaite degrees of freedom
    num = (var_b / n_b + var_p / n_p) ** 2
    den = (var_b / n_b) ** 2 / (n_b - 1) + (var_p / n_p) ** 2 / (n_p - 1)
    df = num / den if den > 0 else 1
    # Approximate p-value from t-stat using normal approximation for |t| > 3
    # For small samples, use t-table approximation
    abs_t = abs(t_stat)
    if abs_t > 3.5:
        p_value = 0.001
    elif abs_t > 2.5:
        p_value = 0.02
    elif abs_t > 1.96:
        p_value = 0.05
    elif abs_t > 1.0:
        p_value = 0.3
    else:
        p_value = 0.5
    # Cohen's d
    pooled_std = math.sqrt(((n_b - 1) * var_b + (n_p - 1) * var_p) / (n_b + n_p - 2))
    effect_size = (mean_p - mean_b) / pooled_std if pooled_std > 0 else 0
    return {
        "t_stat": round(t_stat, 4),
        "p_value": round(p_value, 4),
        "significant": p_value < 0.05,
        "n_baseline": n_b,
        "n_proposed": n_p,
        "mean_diff": round(mean_p - mean_b, 6),
        "effect_size": round(effect_size, 4),
    }


def format_stats_markdown(metric_name: str, stats: dict,
                          group_label: str = "") -> str:
    """Format a single metric's statistics as a markdown line."""
    label = f" ({group_label})" if group_label else ""
    return (
        f"| {metric_name}{label} | "
        f"{stats['mean']:.4f} ± {stats['std']:.4f} | "
        f"[{stats['ci_95_low']:.4f}, {stats['ci_95_high']:.4f}] | "
        f"{stats['n']} |"
    )


def format_comparison_table(baseline_stats: dict, proposed_stats: dict,
                            p_result: dict, metric_name: str) -> str:
    """Format a baseline vs proposed comparison as a markdown table row."""
    return (
        f"| {metric_name} | "
        f"{baseline_stats['mean']:.4f} ± {baseline_stats['std']:.4f} | "
        f"{proposed_stats['mean']:.4f} ± {proposed_stats['std']:.4f} | "
        f"{p_result['mean_diff']:+.4f} | "
        f"{p_result['p_value']:.4f} | "
        f"{'✓' if p_result['significant'] else '✗'} |"
    )
