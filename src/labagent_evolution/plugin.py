"""EvolutionPlugin - system self-evolution via persistent memory of past lessons.

Listens to `session/end`. When a review is included in the payload,
distills the major issues into a "lessons learned" list and persists
to a JSONL memory file. On `setup`, exposes the recent lessons so
the CLI/orchestrator can inject them into prompts at session start.

This is the SOTA self-evolution pattern: the system "remembers" what
went wrong in past runs and steers future runs away from the same mistakes.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Optional

from labagent.plugin import Context

logger = logging.getLogger(__name__)


class EvolutionPlugin:
    name = "evolution"
    inject = []

    def __init__(self, memory_path: Path | str = None, max_entries: int = 20) -> None:
        # Default: ~/.labagent/evolution.jsonl
        if memory_path is None:
            memory_path = Path.home() / ".labagent" / "evolution.jsonl"
        self._path = Path(memory_path)
        self._max = max_entries
        self._ctx: Optional[Context] = None

    def setup(self, ctx: Context) -> None:
        self._ctx = ctx
        self._path.parent.mkdir(parents=True, exist_ok=True)
        ctx.on("session/end", lambda p: self._on_session_end(p))
        logger.info("evolution plugin: ready (memory=%s, max=%d)", self._path, self._max)

    def _on_session_end(self, payload: dict[str, Any]) -> None:
        run_id = payload.get("run_id", "run")
        review = payload.get("review") or {}
        scores = review.get("scores") or {}
        major_issues = review.get("major_issues") or []
        minor_issues = review.get("minor_issues") or []
        summary = review.get("summary", "")
        if not review:
            return
        lessons = self._distill_lessons(scores, major_issues, minor_issues, summary)
        entry = {
            "run_id": run_id,
            "ts": time.time(),
            "scores": scores,
            "recommendation": review.get("recommendation"),
            "lessons": lessons,
        }
        self._append(entry)
        ev = {
            "run_id": run_id,
            "lessons_text": "\n".join(f"- {l}" for l in lessons),
            "n_lessons": len(lessons),
        }
        if self._ctx is not None:
            self._ctx.emit("evolution/lessons", ev)

    def _distill_lessons(self, scores: dict, major: list, minor: list, summary: str) -> list[str]:
        """Turn reviewer feedback into actionable lessons for next run."""
        out = []
        # If low novelty, suggest more ground-breaking framing
        if scores.get("novelty", 5) <= 2:
            out.append("Need more novel framing (e.g. cross-domain analogy, new problem decomposition)")
        # If low soundness, call out likely causes
        if scores.get("soundness", 5) <= 2:
            out.append("Methodology rigor issue — check for: missing baselines, no statistical test, code that didn't run, missing proofs")
        # If low clarity, suggest adding structure
        if scores.get("clarity", 5) <= 2:
            out.append("Writing structure issue — add clear section anchors, real sub-headings, explicit figure/table captions")
        # If low significance, suggest stronger claims
        if scores.get("significance", 5) <= 2:
            out.append("Result strength issue — scale up the experiment, add multiple seeds, compare with SOTA baselines")
        # Carry forward any reviewer-mentioned issues that map to known SOTA gaps
        keywords_to_lessons = [
            (("baseline", "comparison", "compar"), "Always run at least one strong baseline (greedy/random/MILP) in the same execution"),
            (("real data", "real dataset", "real-world"), "Use a public real dataset (e.g. NYC Citi Bike, Kaggle) instead of purely synthetic"),
            (("scale", "scalab", "thousand", "1000"), "Demonstrate scaling on multiple N (e.g. N=50/200/1000) with timing tables"),
            (("statistic", "p-value", "significance"), "Run multiple seeds (≥3) and report mean ± std with statistical test"),
            (("ablation",), "Add at least one explicit ablation: drop a key component and show degradation"),
            (("code", "truncat", "incomplete"), "Make sure generated code has main() and prints metrics, not truncated"),
            (("self-fabric", "hallucinat", "no real"), "Do not invent numbers; cite only what's in the actual run output"),
        ]
        all_issues_text = " ".join(major + minor + [summary]).lower()
        for kws, lesson in keywords_to_lessons:
            if any(kw in all_issues_text for kw in kws):
                if lesson not in out:
                    out.append(lesson)
        # Carry forward major issues verbatim (truncated)
        for m in major[:3]:
            tag = m[:80]
            if tag and tag not in " ".join(out):
                out.append(f"Reviewer flagged: {tag}")
        return out

    def _append(self, entry: dict) -> None:
        """Append to JSONL memory, then cap to max_entries."""
        if not self._path.exists():
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.touch()
        with self._path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        # Cap
        lines = self._path.read_text(encoding="utf-8").splitlines()
        if len(lines) > self._max:
            keep = lines[-self._max:]
            self._path.write_text("\n".join(keep) + "\n", encoding="utf-8")

    def load_recent_lessons(self, n: int = 5) -> list[dict]:
        """Return the most recent n lesson entries from memory."""
        if not self._path.exists():
            return []
        out = []
        for line in self._path.read_text(encoding="utf-8").splitlines()[-n:]:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    @staticmethod
    def _format_lessons_for_prompt(entries: list[dict]) -> str:
        """Format lessons as a prompt-injectable block."""
        if not entries:
            return ""
        lines = ["[SYSTEM: Past session lessons learned — apply to current run]"]
        for e in entries:
            score_str = ", ".join(f"{k}={v}" for k, v in (e.get("scores") or {}).items())
            lines.append(f"## Past run {e.get('run_id', '?')} (scores: {score_str})")
            for lesson in e.get("lessons", [])[:5]:
                lines.append(f"- {lesson}")
        lines.append("[END SYSTEM]")
        return "\n".join(lines)
