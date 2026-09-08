"""labagent_multi_seed - multi-seed execution with statistical aggregation."""
from .plugin import MultiSeedPlugin
from .stats import compute_stats, compute_p_value, format_stats_markdown, format_comparison_table

__all__ = ["MultiSeedPlugin", "compute_stats", "compute_p_value",
           "format_stats_markdown", "format_comparison_table"]
