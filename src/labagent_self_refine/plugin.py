"""SelfRefinePlugin - reads self-review and triggers code/writing regeneration.

After self-review, if scores are below threshold (< 3), emits
`pipeline/refine` events that tell the CLI to re-generate code + writing
with review-aware prompts. This closes the self-evolution loop:
the system learns from its own mistakes and fixes them automatically.

Architecture:
  session/end (with review) → check scores → emit pipeline/refine
  CLI listens → re-runs code + writing steps with review-aware prompts
  → re-experiments → re-builds paper → re-reviews (up to max_iterations)
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable, Optional

from labagent.plugin import Context

logger = logging.getLogger(__name__)

REFINE_CODE_SYSTEM = (
    "你是 Python 工程师。你之前生成的代码被审稿人批评了。\n"
    "以下是审稿人的主要问题:\n{issues}\n\n"
    "请根据上述反馈重新生成代码。要求:\n"
    "1. 用 ```python 开头,``` 结尾包裹代码\n"
    "2. 必须实现并对比至少 1 个 strong baseline\n"
    "3. 代码末尾用 print 输出 `metric_name: value` 格式的关键指标\n"
    "4. 必须包含 `if __name__ == \"__main__\":` 块\n"
    "5. 直接使用真实数据集(见下方数据集信息)\n"
    "6. 确保代码完整可运行,不要截断\n"
    "7. **离线红线**:运行环境无网络,严禁 urllib/requests 下载外部数据;"
    "数据一律在脚本内用固定种子生成,或读取 pilot_data 本地文件\n"
    "8. **反偷懒红线**:严禁输出占位符/玩具指标(如对 1..N 求和);"
    "指标必须来自对建模方案中具体模型的真实计算,且每个指标与"
    "审稿人指出的问题一一对应"
)

REFINE_WRITING_SYSTEM = (
    "你是学术论文写作专家。你之前生成的论文被审稿人批评了。\n"
    "以下是审稿人的主要问题:\n{issues}\n\n"
    "请根据上述反馈重新撰写论文。要求:\n"
    "1. 用中文撰写\n"
    "2. 结构清晰:摘要 + 引言 + 方法 + 实现 + 结果 + 结论\n"
    "3. 不要编造数字——只使用实验输出中实际出现的指标\n"
    "4. 方法描述要具体,不要只列出组件名称\n"
    "5. 确保论文完整性,不要截断"
)

# English counterparts for conference templates (iclr2026 / neurips2026 / acl).
REFINE_CODE_SYSTEM_EN = (
    "You are a Python engineer. Your previously generated code was criticised "
    "by the reviewer.\n"
    "The reviewer's main issues:\n{issues}\n\n"
    "Regenerate the code addressing that feedback. Requirements:\n"
    "1. Wrap the code in ```python ... ```\n"
    "2. Implement and compare at least 1 strong baseline\n"
    "3. Print key metrics as `metric_name: value` lines at the end\n"
    "4. Include an `if __name__ == \"__main__\":` block\n"
    "5. Use the real dataset directly (see the dataset information below)\n"
    "6. The code must be complete and runnable, never truncated\n"
    "7. **Offline red line**: the runtime has no network access — NEVER "
    "download external data via urllib/requests; generate all data in-script "
    "with a fixed seed or read local files under pilot_data/\n"
    "8. **Anti-laziness red line**: never output placeholder/toy metrics "
    "(e.g. summing 1..N); metrics must come from actually computing the model "
    "described in the modelling plan, and each metric must address one of the "
    "reviewer's issues"
)

REFINE_WRITING_SYSTEM_EN = (
    "You are an academic paper writing expert. Your previously written paper was "
    "criticised by the reviewer.\n"
    "The reviewer's main issues:\n{issues}\n\n"
    "Rewrite the paper addressing that feedback. Requirements:\n"
    "1. Write entirely in English\n"
    "2. Clear structure: abstract + introduction + method + implementation + "
    "results + conclusion\n"
    "3. Never fabricate numbers — only use metrics that actually appear in the "
    "experiment output\n"
    "4. Method descriptions must be concrete, not just a list of component names\n"
    "5. Keep the paper complete, never truncate it"
)


class SelfRefinePlugin:
    name = "self_refine"
    inject = ["llm_call"]

    def __init__(self, llm_call: Callable = None, threshold: int = 3,
                 max_iterations: int = 2, out_dir: Path | str = None) -> None:
        self._llm = llm_call
        self._threshold = threshold
        self._max_iter = max_iterations
        self._out_dir = Path(out_dir) if out_dir else (Path.cwd() / ".refine")
        self._ctx: Optional[Context] = None
        self._iteration = 0

    def setup(self, ctx: Context) -> None:
        if self._llm is None:
            self._llm = ctx.require("llm_call")
        self._ctx = ctx
        self._out_dir.mkdir(parents=True, exist_ok=True)
        ctx.on("session/end", lambda p: self._on_session_end(p))
        logger.info("self-refine: ready (threshold=%d, max_iter=%d)",
                     self._threshold, self._max_iter)

    def _on_session_end(self, payload: dict[str, Any]) -> None:
        review = payload.get("review") or {}
        scores = review.get("scores") or {}
        if not scores:
            return
        avg_score = sum(scores.values()) / len(scores) if scores else 0
        if avg_score >= self._threshold:
            logger.info("self-refine: scores %.1f >= threshold %d, no refinement needed",
                        avg_score, self._threshold)
            return
        if self._iteration >= self._max_iter:
            logger.info("self-refine: max iterations (%d) reached, stopping",
                        self._max_iter)
            return
        self._iteration += 1
        # Extract actionable issues
        major_issues = review.get("major_issues") or []
        minor_issues = review.get("minor_issues") or []
        issues_text = "\n".join(
            f"- Major: {m}" for m in major_issues[:5]
        ) + "\n" + "\n".join(
            f"- Minor: {m}" for m in minor_issues[:3]
        )
        # Build code refine prompt
        code_prompt = REFINE_CODE_SYSTEM.format(issues=issues_text)
        # Build writing refine prompt
        writing_prompt = REFINE_WRITING_SYSTEM.format(issues=issues_text)
        ev = {
            "run_id": payload.get("run_id", "run"),
            "iteration": self._iteration,
            "max_iterations": self._max_iter,
            "scores": scores,
            "avg_score": round(avg_score, 2),
            "major_issues": major_issues,
            "code_refine_system": code_prompt,
            "writing_refine_system": writing_prompt,
        }
        # Persist
        (self._out_dir / f"refine_{self._iteration}.json").write_text(
            json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        if self._ctx is not None:
            self._ctx.emit("pipeline/refine", ev)
        logger.info("self-refine: iteration %d/%d triggered (avg_score=%.1f)",
                     self._iteration, self._max_iter, avg_score)

    def get_refine_prompts(self, review: dict, output_language: str = "zh") -> tuple[str, str]:
        """Return (code_refine_system, writing_refine_system) from a review dict."""
        major_issues = review.get("major_issues") or []
        minor_issues = review.get("minor_issues") or []
        issues_text = "\n".join(
            f"- Major: {m}" for m in major_issues[:5]
        ) + "\n" + "\n".join(
            f"- Minor: {m}" for m in minor_issues[:3]
        )
        if output_language == "en":
            return (
                REFINE_CODE_SYSTEM_EN.format(issues=issues_text),
                REFINE_WRITING_SYSTEM_EN.format(issues=issues_text),
            )
        return (
            REFINE_CODE_SYSTEM.format(issues=issues_text),
            REFINE_WRITING_SYSTEM.format(issues=issues_text),
        )
