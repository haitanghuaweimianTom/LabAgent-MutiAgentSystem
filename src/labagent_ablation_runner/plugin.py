"""AblationRunnerPlugin - proposes & records component ablations.

Subscribes to `experiment/result`. When a baseline run succeeds, asks the
LLM to propose 1-2 component ablations, emits `ablation/proposals` with
the suggestions, and persists them.

The actual running of ablated code can be done downstream by the
experiment_runner (we just provide the proposal list + baseline metric).
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Callable, Optional

from labagent.plugin import Context

logger = logging.getLogger(__name__)

PROPOSER_SYSTEM = (
    "你是一位研究方法学专家。基于给定的算法描述,提出 1-3 个 component ablation 实验。"
    "每个 ablation 应该删去/替换一个核心组件,用以证明该组件的贡献。"
    "严格以 JSON 数组输出,不要其他文字。格式:\n"
    '[{"name": "ablation_id", "modification": "具体改了什么", "expected_impact": "为什么这能展示 X 的贡献"}]'
)


def _first_json_array(text: str) -> list:
    text = re.sub(
        r"^(The user.*?|I need to.*?|Let me.*?|Sure[,!.].*?|OK[,!.].*?)(?=\n\n|```|\n#|\Z)",
        "", text or "", count=1, flags=re.DOTALL,
    ).lstrip()
    start = text.find("[")
    if start < 0:
        return []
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
            elif c == "[":
                depth += 1
            elif c == "]":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start : i + 1])
                    except json.JSONDecodeError:
                        return []
    return []


class AblationRunnerPlugin:
    name = "ablation_runner"
    inject = ["llm_call"]

    def __init__(self, llm_call: Callable = None, out_dir: Path | str = None,
                 max_proposals: int = 2, baseline_only: bool = False) -> None:
        self._llm = llm_call
        self._out_dir = Path(out_dir) if out_dir else (Path.cwd() / ".ablations")
        self._max = max_proposals
        self._baseline_only = baseline_only
        self._proposed_runs: set[str] = set()
        self._ctx: Optional[Context] = None

    def setup(self, ctx: Context) -> None:
        if self._llm is None:
            self._llm = ctx.require("llm_call")
        self._ctx = ctx
        self._out_dir.mkdir(parents=True, exist_ok=True)
        ctx.on("experiment/result", lambda p: self._on_experiment(p))
        logger.info("ablation-runner plugin: ready (max=%d)", self._max)

    def _on_experiment(self, payload: dict[str, Any]) -> None:
        if payload.get("returncode") != 0:
            return
        run_id = payload.get("run_id", "run")
        if self._baseline_only:
            if not payload.get("is_baseline"):
                return
            if run_id in self._proposed_runs:
                return
            self._proposed_runs.add(run_id)
        stdout = payload.get("stdout", "")
        # Get the original code (for context) - might be in another field
        # We'll just propose based on stdout; downstream knows more.
        proposals = self._propose_ablation(
            algorithm_desc="see original code; output shows: " + stdout[:1000],
            baseline_output=stdout[:1000],
        )
        if not proposals:
            return
        # Cap
        proposals = proposals[: self._max]
        ev = {
            "run_id": run_id,
            "baseline_output": stdout[:2000],
            "code": payload.get("code", ""),
            "proposals": proposals,
        }
        (self._out_dir / f"{run_id}-ablation.json").write_text(
            json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        if self._ctx is not None:
            self._ctx.emit("ablation/proposals", ev)

    def _propose_ablation(self, algorithm_desc: str, baseline_output: str) -> list:
        user = (
            "【算法描述】\n" + algorithm_desc + "\n\n"
            "【baseline 输出】\n" + baseline_output + "\n\n"
            f"请提出 {self._max} 个 ablation 实验。"
        )
        try:
            resp = self._llm(PROPOSER_SYSTEM, user, max_tokens=1500)
            content = resp.get("choices", [{}])[0].get("message", {}).get("content", "")
            return _first_json_array(content)
        except Exception as e:
            logger.warning("ablation proposer failed: %s", e)
            return []
