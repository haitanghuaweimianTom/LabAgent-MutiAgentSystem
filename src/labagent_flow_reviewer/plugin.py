"""Flow & readability reviewer: an independent logic-review agent.

Unlike the academic self-reviewer (novelty / soundness / significance), this
agent reads the paper **from the top** and audits only reading-flow problems:

1. 卡壳 (snag): abrupt transitions, broken context, logical jumps;
2. 不清晰 (unclear): vague references, contradictory statements;
3. 生造词 (coined terms): undefined invented terminology, stiff hybrid wording;
4. 长难句 (run-on sentences): overly long nested sentences that must be split.

The output is structured JSON so the refine loop can consume the issues.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

FLOW_REVIEW_SYSTEM_ZH = (
    "你是论文可读性与逻辑审查员,独立于学术质量评审。请从头逐段通读整篇论文,"
    "只检查以下四类可读性问题:\n"
    "1. 卡壳:上下文断裂、段落衔接突兀、逻辑跳跃、前后话题无关过渡;\n"
    "2. 不清晰:指代不明、表述含糊、前后矛盾、术语首次出现未解释;\n"
    "3. 生造词:未定义的自造术语、中英混杂的生硬直译词、不符合学术惯例的表述;\n"
    "4. 长难句:超过 60 字或三层以上嵌套的句子,应拆分为短句。\n"
    "若有论文结构骨架(会议章节要求),还需指出缺失或顺序错误的章节。\n"
    "最多列出 10 条最重要的问题,每条给出类型、位置、原文摘录和修改建议。"
    "严格以 JSON 输出,不要任何其他文字。JSON 格式:\n"
    '{"flow_score": 1-5整数(整体流畅度), '
    '"issues": [{"type": "卡壳|不清晰|生造词|长难句|结构", '
    '"location": "章节/段落", "quote": "原句摘录(<=60字)", '
    '"fix": "修改建议"}], "summary": "一段总体评价"}'
)

FLOW_REVIEW_SYSTEM_EN = (
    "You are a paper flow & readability auditor, independent of the academic "
    "reviewer. Read the whole paper from the top, paragraph by paragraph, and "
    "audit ONLY the following readability problems:\n"
    "1. Snags: broken context, abrupt transitions, logical jumps;\n"
    "2. Unclear: vague references, contradictions, undefined terms on first "
    "use;\n"
    "3. Coined terms: invented jargon, stiff literal translations, "
    "non-standard academic phrasing;\n"
    "4. Run-on sentences: sentences over 60 words or with 3+ nesting levels "
    "that must be split.\n"
    "If a paper-structure skeleton (venue section requirements) is provided, "
    "also flag missing or mis-ordered sections.\n"
    "List at most 10 of the most important issues, each with type, location, "
    "a quote from the original text and a concrete fix. Output strictly JSON "
    "with no other text. JSON format:\n"
    '{"flow_score": integer 1-5 (overall flow), '
    '"issues": [{"type": "snag|unclear|coined_term|run_on|structure", '
    '"location": "section/paragraph", "quote": "quoted text (<=60 words)", '
    '"fix": "concrete fix"}], "summary": "one-paragraph overall assessment"}'
)


def _first_json(text: str) -> Optional[dict]:
    """Extract the first balanced JSON object from an LLM response."""
    # Strip leading thinking traces if present.
    text = re.sub(
        r"^(The user.*?|I need to.*?|Let me.*?|Sure[,!.].*?|OK[,!.].*?)"
        r"(?=\n\n|```|\n#|\Z)",
        "", text or "", count=1, flags=re.DOTALL,
    ).lstrip()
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


_VALID_TYPES_ZH = {"卡壳", "不清晰", "生造词", "长难句", "结构"}
_VALID_TYPES_EN = {"snag", "unclear", "coined_term", "run_on", "structure"}


def _normalize_flow_payload(payload: dict, output_language: str) -> dict:
    """Coerce the raw LLM payload into a stable schema."""
    if not isinstance(payload, dict):
        payload = {}
    try:
        score = int(payload.get("flow_score") or 3)
    except (TypeError, ValueError):
        score = 3
    score = max(1, min(5, score))
    valid = _VALID_TYPES_EN if output_language == "en" else _VALID_TYPES_ZH
    issues: list[dict] = []
    for it in payload.get("issues") or []:
        if not isinstance(it, dict):
            continue
        itype = str(it.get("type", "")).strip()
        if itype not in valid:
            continue
        issues.append({
            "type": itype,
            "location": str(it.get("location", ""))[:120],
            "quote": str(it.get("quote", ""))[:200],
            "fix": str(it.get("fix", ""))[:300],
        })
    return {
        "flow_score": score,
        "issues": issues[:10],
        "summary": str(payload.get("summary", ""))[:1000],
    }


class FlowReviewerPlugin:
    """Independent flow/logic reviewer plugin."""

    name = "flow_reviewer"
    inject = ["llm_call"]

    def __init__(self, llm_call: Callable = None, out_dir: Path | str = None) -> None:
        self._llm = llm_call
        self._out_dir = Path(out_dir) if out_dir else (Path.cwd() / ".flow_reviews")

    def setup(self, ctx) -> None:
        if self._llm is None:
            self._llm = ctx.require("llm_call")
        self._out_dir.mkdir(parents=True, exist_ok=True)

    def review_flow(self, paper: str, *, run_id: str = "run",
                    output_language: str = "zh",
                    skeleton_briefs: str = "") -> dict[str, Any]:
        """Audit reading flow of a full paper. Returns a normalized payload."""
        system = FLOW_REVIEW_SYSTEM_ZH if output_language != "en" else FLOW_REVIEW_SYSTEM_EN
        if skeleton_briefs:
            system += ("\n\n论文结构骨架(章节要求):\n" if output_language != "en"
                       else "\n\nPaper-structure skeleton (section requirements):\n")
            system += skeleton_briefs
        user = ("请从头通读以下论文并输出 JSON 审查结果:\n\n===\n"
                if output_language != "en" else
                "Read the following paper from the top and output the JSON "
                "audit result:\n\n===\n")
        user += f"{paper[:9000]}\n===\n"
        try:
            resp = self._llm(system, user, max_tokens=2500)
            content = resp.get("choices", [{}])[0].get("message", {}).get("content", "")
            payload = _first_json(content) or {}
        except Exception as e:
            logger.warning("flow review LLM call failed: %s", e)
            payload = {}
        result = _normalize_flow_payload(payload, output_language)
        result.update({
            "run_id": run_id,
            "audited_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        })
        return result

    # ---- Plugin event hook (standalone usage outside the CLI pipeline) ----
    def _on_session_end(self, payload: dict[str, Any]) -> None:
        paper = payload.get("paper_md") or payload.get("paper") or ""
        if not paper:
            return
        run_id = payload.get("run_id", "run")
        result = self.review_flow(paper, run_id=run_id)
        (self._out_dir / f"{run_id}-flow.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8",
        )
