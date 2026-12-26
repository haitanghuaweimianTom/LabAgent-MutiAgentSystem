"""Context Guard & Budget Defense Utilities.

Prevents context window overflow, prompt bloat, and truncation failures in long-horizon
tool execution and multi-stage workflow pipelines.

Defenses:
1. Head-Tail Context Truncation: Preserves initial operational parameters and terminal error
   stack traces while compressing massive middle repetitive logs.
2. Token Budget Sizing: Dynamically allocates max output tokens per workflow stage.
3. Truncated JSON / Code Repair: Automatically detects unfinished Markdown/JSON fences.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

__all__ = [
    "safe_truncate_context",
    "get_recommended_max_tokens",
    "repair_truncated_json_or_markdown",
]


def safe_truncate_context(
    text: str,
    max_chars: int = 4000,
    head_ratio: float = 0.35,
) -> str:
    """Safely truncate oversized context, stdout, or error logs using head-tail windowing.

    Preserves the initial execution configuration (head) and the fatal stacktrace /
    evaluation metrics (tail), which are critical for model diagnosis.

    Args:
        text: Input text, error traceback, or stdout.
        max_chars: Maximum character limit allowed in the prompt.
        head_ratio: Fraction of max_chars reserved for the head segment.

    Returns:
        Safely windowed text within max_chars.
    """
    if not text or len(text) <= max_chars:
        return text

    head_chars = int(max_chars * head_ratio)
    tail_chars = max_chars - head_chars
    omitted = len(text) - (head_chars + tail_chars)

    head_part = text[:head_chars].rstrip()
    tail_part = text[-tail_chars:].lstrip()

    marker = f"\n\n[... Context Guard: Truncated {omitted:,} characters of intermediate output ...]\n\n"
    return f"{head_part}{marker}{tail_part}"


def get_recommended_max_tokens(stage_name: str) -> int:
    """Return recommended max_tokens allocation tailored to stage output requirements.

    Prevents output truncation while respecting provider context limits.
    """
    stage_lower = stage_name.lower()
    if any(k in stage_lower for k in ("paper", "assembly", "manuscript", "report")):
        return 6000
    elif any(k in stage_lower for k in ("code", "solver", "experiment", "script")):
        return 4000
    elif any(k in stage_lower for k in ("review", "debrief", "audit")):
        return 3000
    elif any(k in stage_lower for k in ("mir", "formulation", "hypothesis")):
        return 2500
    elif any(k in stage_lower for k in ("route", "intent", "classify")):
        return 500
    return 3000


def repair_truncated_json_or_markdown(text: str) -> str:
    """Best-effort heuristic repair for truncated LLM responses (e.g. unclosed code fence or braces)."""
    cleaned = text.strip()
    if not cleaned:
        return cleaned

    # 1. Close unclosed code fences
    fence_count = cleaned.count("```")
    if fence_count % 2 != 0:
        cleaned += "\n```"

    # 2. Close unclosed curly braces in JSON snippets
    if "{" in cleaned:
        open_braces = cleaned.count("{")
        close_braces = cleaned.count("}")
        if open_braces > close_braces:
            cleaned += "\n" + ("}" * (open_braces - close_braces))

    return cleaned
