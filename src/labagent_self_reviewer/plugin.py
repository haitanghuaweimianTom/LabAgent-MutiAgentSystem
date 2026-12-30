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
    "3-5 条主要问题、3-5 条次要问题、1 段总体评价。\n\n"
    "**评分校准 (必须遵守)**:\n"
    "- 本论文由自动化科研管线在离线沙箱中生成:实验数据只能由脚本内固定"
    " 种子合成/仿真生成,无法使用真实公开数据集或联网资源。若论文已在假设"
    " 或实验设置中如实声明这一约束,则**不应**因'未使用真实数据集'直接扣"
    " soundness/significance 分。\n"
    "- 评审重点放在**内部一致性**:① 方法声称的组件与实验实际覆盖的组件"
    " 是否匹配;② 指标是否来自真实运行(有 run 证据)而非编造;③ 结论是否"
    " 与数据相符、有无夸大。\n"
    "- 若论文内部一致、证据链完整、声明诚实,即使实验规模有限,也应给出"
    " borderline 及以上的评分;扣重分必须有论文内部的具体矛盾作为依据,"
    " 不得引用论文外部的标准缺失作为扣分理由。\n\n"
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
            system += (
                " Write all review text (issues, summary, recommendation) "
                "in English.\n\n"
                "**Score calibration (mandatory)**: this paper was produced by "
                "an automated research pipeline running in an OFFLINE sandbox — "
                "experimental data can only be generated in-script with fixed "
                "seeds; real public datasets and network resources are "
                "unavailable. If the paper honestly declares this constraint in "
                "its assumptions or experimental setup, do NOT deduct "
                "soundness/significance merely for 'no real-world dataset'. "
                "Focus on INTERNAL consistency: (a) method claims vs "
                "experimental coverage; (b) metrics from real runs vs "
                "fabricated; (c) conclusions supported by the data. If the "
                "paper is internally consistent with an honest evidence chain, "
                "give borderline or above even with limited experimental "
                "scale; heavy deductions require a concrete internal "
                "contradiction, not the absence of external standards."
            )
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
            resp = self._llm(system, user, max_tokens=4000)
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
