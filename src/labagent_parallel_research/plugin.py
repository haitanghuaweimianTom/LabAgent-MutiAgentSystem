"""ParallelResearchPlugin - explores multiple research directions in parallel.

Subscribes to `step/start` for the "research" step. Generates N alternative
research directions, scores each, picks the best, and emits
`research/directions` with the choice. The chosen direction's expanded
text becomes the research-step output for the rest of the pipeline.

This implements the "tournament" or "parallel exploration" pattern from
AI-Scientist / SakanaAI v2: rather than committing to one direction after
one LLM call, fan out N candidates, score them, then proceed with the
strongest.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Callable, Optional

from labagent.plugin import Context

logger = logging.getLogger(__name__)

DIRECTIONS_SYSTEM = (
    "你是一位科研规划专家。基于给定的研究问题,提出 3 个不同的高层研究方向"
    "(不同方法路线,不是同一方法的不同变体)。每个方向需简洁描述目标、方法、"
    "预期贡献,以及 1-5 分的新颖性 / 可行性 / 影响力评分。"
    "严格以 JSON 数组输出,不要其他文字。格式:\n"
    '[{"id": "D1", "title": "...", "approach": "...", "novelty": N, "feasibility": N, "impact": N}]'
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


class ParallelResearchPlugin:
    name = "parallel_research"
    inject = ["llm_call"]

    def __init__(self, llm_call: Callable = None, out_dir: Path | str = None,
                 n_directions: int = 3) -> None:
        self._llm = llm_call
        self._out_dir = Path(out_dir) if out_dir else (Path.cwd() / ".directions")
        self._n = n_directions
        self._ctx: Optional[Context] = None

    def setup(self, ctx: Context) -> None:
        if self._llm is None:
            self._llm = ctx.require("llm_call")
        self._ctx = ctx
        self._out_dir.mkdir(parents=True, exist_ok=True)
        ctx.on("step/start", lambda p: self._on_step_start(p))
        logger.info("parallel-research plugin: ready (n=%d)", self._n)

    def _on_step_start(self, payload: dict[str, Any]) -> None:
        if payload.get("step") != "research":
            return
        run_id = payload.get("run_id", "run")
        problem = payload.get("problem", "")
        if not problem:
            return
        directions = self._propose_directions(problem)
        if not directions:
            return
        chosen_id = self._pick_best(directions)
        chosen = next((d for d in directions if d["id"] == chosen_id), directions[0])
        ev = {
            "run_id": run_id,
            "directions": directions,
            "chosen_id": chosen_id,
            "chosen_content": chosen.get("approach", chosen.get("title", "")),
        }
        (self._out_dir / f"{run_id}-directions.json").write_text(
            json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        if self._ctx is not None:
            self._ctx.emit("research/directions", ev)

    def _propose_directions(self, problem: str) -> list:
        user = f"【研究问题】{problem}\n\n请提出 {self._n} 个不同的研究方向。"
        try:
            resp = self._llm(DIRECTIONS_SYSTEM, user, max_tokens=2500)
            content = resp.get("choices", [{}])[0].get("message", {}).get("content", "")
            directions = _first_json_array(content)
            # Make sure each has an id
            for i, d in enumerate(directions):
                d.setdefault("id", f"D{i+1}")
            return directions[: self._n]
        except Exception as e:
            logger.warning("parallel-research proposer failed: %s", e)
            return []

    @staticmethod
    def _pick_best(directions: list) -> str:
        """Pick the direction with the highest combined score (novelty+feasibility+impact).

        For ties, prefers higher novelty.
        """
        def score(d):
            return (d.get("novelty", 0) + d.get("feasibility", 0) + d.get("impact", 0),
                    d.get("novelty", 0))
        if not directions:
            return ""
        return max(directions, key=score)["id"]
