"""SelfReviewerPlugin - ICLR-style post-hoc review of the generated paper.

Subscribes to `session/end`, sends the paper markdown + experiment results
to the LLM as a "reviewer", emits `review/result` with structured scores.

This is SakanaAI v2's self-review step: the same LLM acts as a reviewer
of its own output, surfacing weaknesses before they go to a human reader.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from labagent.plugin import Context

logger = logging.getLogger(__name__)

# ICLR-style reviewer prompt (similar to SakanaAI v2 / OpenAI Reviewer-GPT)
REVIEWER_SYSTEM = (
    "你是一位严谨的同行评审专家,按 ICLR 2024/2025 评审标准审阅一篇论文。"
    "请基于论文的清晰度、新颖性、严谨性、影响力 4 个维度独立打分(1-5 整数),"
    "并给出总体接受建议(accept/weak accept/borderline/weak reject/reject)、"
    "3-5 条主要问题、3-5 条次要问题、1 段总体评价。"
    "严格以 JSON 输出,不要任何其他文字。JSON 格式:\n"
    '{"scores": {"novelty": N, "soundness": N, "clarity": N, "significance": N}, '
    '"recommendation": "...", "major_issues": ["..."], "minor_issues": ["..."], '
    '"summary": "..."}'
)


def _strip_thinking(text: str) -> str:
    """Remove leading 'The user wants me to...' thinking patterns."""
    return re.sub(
        r"^(The user.*?|I need to.*?|Let me.*?|Sure[,!.].*?|OK[,!.].*?)(?=\n\n|```|\n#|\Z)",
        "", text or "", count=1, flags=re.DOTALL,
    ).lstrip()


def _first_json(text: str) -> Optional[dict]:
    text = _strip_thinking(text)
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    escape = False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start : i + 1])
                    except json.JSONDecodeError:
                        return None
    return None


class SelfReviewerPlugin:
    name = "self_reviewer"
    inject = ["llm_call"]

    def __init__(self, llm_call: Callable = None, out_dir: Path | str = None) -> None:
        self._llm = llm_call
        self._out_dir = Path(out_dir) if out_dir else (Path.cwd() / ".self_reviews")
        self._ctx: Optional[Context] = None

    def setup(self, ctx: Context) -> None:
        if self._llm is None:
            self._llm = ctx.require("llm_call")
        else:
            ctx.register("llm_call", self._llm)  # make available to other plugins
        self._ctx = ctx
        self._out_dir.mkdir(parents=True, exist_ok=True)
        ctx.on("session/end", lambda p: self._on_session_end(p))
        logger.info("self-reviewer plugin: ready (out_dir=%s)", self._out_dir)

    def _on_session_end(self, payload: dict[str, Any]) -> None:
        paper = payload.get("paper_md") or payload.get("paper") or ""
        if not paper:
            logger.warning("self-reviewer: no paper_md in session/end payload, skipping")
            return
        run_id = payload.get("run_id", "run")
        review = self.review_paper(paper, run_id=run_id)
        if self._ctx is not None:
            self._ctx.emit("review/result", review)
        # Persist
        out_file = self._out_dir / f"{run_id}-review.json"
        out_file.write_text(
            json.dumps(review, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def review_paper(self, paper: str, *, run_id: str = "run",
                     output_language: str = "zh") -> dict[str, Any]:
        """Public: review a paper (used by tests and CLI)."""
        system = REVIEWER_SYSTEM
        if output_language == "en":
            system += (" Write all review text (issues, summary, recommendation) "
                       "in English.")
        user = (
            "请审阅以下论文:\n\n"
            "===\n"
            f"{paper[:8000]}"
            "\n===\n\n"
            "请按 system 要求以 JSON 输出评审结果。"
        ) if output_language == "zh" else (
            "Review the following paper:\n\n"
            "===\n"
            f"{paper[:8000]}"
            "\n===\n\n"
            "Output the review as JSON as required by the system prompt."
        )
        try:
            resp = self._llm(system, user, max_tokens=2000)
            content = resp.get("choices", [{}])[0].get("message", {}).get("content", "")
            parsed = _first_json(content) or {}
            return {
                "run_id": run_id,
                "scores": parsed.get("scores", {}),
                "recommendation": parsed.get("recommendation", "unknown"),
                "major_issues": parsed.get("major_issues", []),
                "minor_issues": parsed.get("minor_issues", []),
                "summary": parsed.get("summary", ""),
                "raw": content[:2000],
            }
        except Exception as e:
            return {
                "run_id": run_id,
                "error": str(e),
                "scores": {},
                "recommendation": "review-failed",
            }
