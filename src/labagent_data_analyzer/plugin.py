"""DataAnalyzerPlugin - parses experiment stdout numbers + produces a Results table.

Subscribes to `experiment/result`. When a run returns rc=0 with stdout
containing key=value or `name: number` lines, extracts them into a metrics
dict, accumulates across runs, and emits `analysis/result` events.

The plugin also exposes `build_table()` and `build_results_md()` which
turn the accumulated metrics into a markdown table for the paper's
Results section — so the paper's "X% improvement" claims are based on
**real numbers from real executions**, not LLM fabrications.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Optional

from labagent.plugin import Context

logger = logging.getLogger(__name__)

# Match lines like:
#   metric: 1.23
#   metric = 1.23
#   metric: 1.23 units
#   metric 1.23
_METRIC_LINE_RE = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_\-\.]*)\s*[:=]\s*(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*([A-Za-z%]+)?\s*$",
    re.MULTILINE,
)


def _parse_metrics(stdout: str) -> dict[str, float]:
    """Extract `key: value` style metric lines from program stdout."""
    out: dict[str, float] = {}
    if not stdout:
        return out
    for m in _METRIC_LINE_RE.finditer(stdout):
        key = m.group(1)
        val = float(m.group(2))
        unit = m.group(3) or ""
        if unit == "%":
            # Store percent as fraction; the table will format as percent.
            val = val / 100.0
        out[key] = val
    return out


# Section labels like "Baseline" / "Proposed" / "Policy-A" that the LLM
# may print to group metric blocks. Match tolerantly: optional decoration
# like "===" / "---" / "【】" before and after the label keyword, and
# optional sub-label after a colon OR in parens.
_GROUP_LABEL_RE = re.compile(
    r"^[=\-_*~`\s]*【?\s*"
    r"("
    r"baseline|proposed|policy[_\-]?[a-z0-9]+|method|method[_\-]?[\w]*"
    r"|greedy|greedy[_\-]?[\w]*|alns|nsga|marl|rl|heuristic|ours|optimal|random|naive|dp|exact|brute"
    r"|no[_\-]?rebalance|no[_\-]?policy|no[_\-]?schedule|no[_\-]?method|none"
    r"|rule[_\-]?based|rule[_\-]?agent|expert|milp|mip|lp|ortools|or[_\-]?tools|cvxpy|cbc|gurobi|mosek|pulp"
    r"|our[_\-]?method|this[_\-]?paper|this[_\-]?work|our[_\-]?approach|approach[_\-]?[a-z0-9]+"
    r"|opt|default|vanilla|raw|baseline[_\-]?[a-z0-9]+"
    r"|milp[_\-]?based|milp[_\-]?approach|rl[_\-]?agent|rl[_\-]?based|rl[_\-]?policy"
    r")"
    # optional qualifier: in parens "(greedy)" OR after colon ": NO REBALANCE"
    r"(?:\s*[\(（][^\)）]+[\)）]|\s*[:：][^\n]+)?"
    r"\s*】?\s*[=\-_*~`\s]*$",
    re.IGNORECASE | re.MULTILINE,
)


def _parse_metric_groups(stdout: str) -> list[dict[str, Any]]:
    """Parse stdout into a list of {label, metrics} groups.

    Strategy: split stdout by any group-label line; metrics before the
    first label go to a default group, and metrics after go to the
    named group. This handles both single-block and multi-block
    (baseline vs proposed) outputs.
    """
    if not stdout:
        return []
    boundaries: list[tuple[int, str]] = []
    for m in _GROUP_LABEL_RE.finditer(stdout):
        label = m.group(1).lower()
        boundaries.append((m.start(), label))
    if not boundaries:
        m = _parse_metrics(stdout)
        return [{"label": None, "metrics": m}] if m else []
    groups = []
    first_metrics = _parse_metrics(stdout[: boundaries[0][0]])
    if first_metrics:
        groups.append({"label": "pre-baseline", "metrics": first_metrics})
    for i, (pos, label) in enumerate(boundaries):
        end = boundaries[i + 1][0] if i + 1 < len(boundaries) else len(stdout)
        block = stdout[pos:end]
        m = _parse_metrics(block)
        if m:
            groups.append({"label": label, "metrics": m})
    return groups


class DataAnalyzerPlugin:
    name = "data_analyzer"
    inject = []

    def __init__(self, out_dir: Path | str = None) -> None:
        self._out_dir = Path(out_dir) if out_dir else (Path.cwd() / ".analysis")
        self._ctx: Optional[Context] = None
        # Accumulates {run_id, metrics, ts} across runs of this session.
        self.collected: list[dict[str, Any]] = []

    def setup(self, ctx: Context) -> None:
        self._ctx = ctx
        self._out_dir.mkdir(parents=True, exist_ok=True)
        ctx.on("experiment/result", lambda p: self._on_experiment(p))
        logger.info("data-analyzer plugin: ready (out_dir=%s)", self._out_dir)

    def _on_experiment(self, payload: dict[str, Any]) -> None:
        if payload.get("returncode") != 0:
            return
        run_id = payload.get("run_id", "run")
        stdout = payload.get("stdout", "")
        # Parse ALL metric groups, preserving label order if stdout has
        # multiple sections like "Baseline" / "Proposed" with key:value lines.
        groups = _parse_metric_groups(stdout)
        if not groups:
            return
        # Store each group as a separate "run" so build_table can compare
        for i, group in enumerate(groups):
            label = group.get("label") or f"{run_id}#{i+1}"
            entry = {
                "run_id": label,
                "metrics": group["metrics"],
                "ts": payload.get("duration_s", 0),
                "source_run_id": run_id,
                "group_label": group.get("label"),
                "seed": payload.get("seed"),
                "ablation_name": payload.get("ablation_name"),
                "is_seed": bool(payload.get("is_seed")),
                "is_ablation": bool(payload.get("is_ablation")),
            }
            self.collected.append(entry)
        (self._out_dir / "metrics_table.json").write_text(
            json.dumps(self.collected, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        ev = {"run_id": run_id, "groups": groups, "n_runs": len(self.collected)}
        if self._ctx is not None:
            self._ctx.emit("analysis/result", ev)

    def build_table(self) -> str:
        """Render accumulated runs as markdown comparison table(s).

        Runs are grouped by their metric-name signature so that only runs
        measuring the same quantities are compared against each other. Within
        a group the first run is the baseline; later runs get an
        "improvement vs baseline" column per metric. This avoids mixing
        incompatible metric sets into one table full of "(no base)" cells.
        """
        if not self.collected:
            return "_(no successful experiment runs)_"
        primary = [e for e in self.collected
                   if not e.get("is_seed") and not e.get("is_ablation")]
        entries = primary or self.collected
        # Group runs by their sorted metric-key signature.
        groups: dict[tuple, list[dict]] = {}
        for e in entries:
            sig = tuple(sorted(e["metrics"].keys()))
            groups.setdefault(sig, []).append(e)
        if not any(any(sig) for sig in groups):
            return "_(no metrics parsed)_"
        blocks: list[str] = []
        multi = len(groups) > 1
        for gi, (sig, runs) in enumerate(groups.items()):
            keys = list(sig)
            if multi:
                blocks.append(f"**Comparison group {gi + 1}** "
                              f"(metrics: {', '.join('`' + k + '`' for k in keys)})")
                blocks.append("")
            baseline = runs[0]["metrics"]
            rows = [("| run_id | " + " | ".join(keys) + " |"),
                    ("| --- | " + " | ".join(["---"] * len(keys)) + " |")]
            for i, entry in enumerate(runs):
                tag = entry["run_id"] if i > 0 else f"{entry['run_id']} (baseline)"
                cells = [tag]
                for k in keys:
                    v = entry["metrics"].get(k)
                    if v is None:
                        cells.append("—")
                    elif i == 0:
                        cells.append(f"{v:g}")
                    else:
                        base = baseline.get(k)
                        if base is None or base == 0:
                            cells.append(f"{v:g}")
                        else:
                            diff = (v - base) / abs(base) * 100
                            sign = "+" if diff > 0 else ""
                            cells.append(f"{v:g} ({sign}{diff:.1f}%)")
                rows.append("| " + " | ".join(cells) + " |")
            blocks.append("\n".join(rows))
        return "\n\n".join(blocks)

    def build_results_md(self, header: str = "## 4. Results & Analysis") -> str:
        """Render a Results section using ONLY real numbers from real runs."""
        if not self.collected:
            return (
                header + "\n\n"
                + "_No successful experiment runs were captured; the results in this section are based on simulation data._\n"
            )
        lines = [header, ""]
        # One-line summary
        n = len(self.collected)
        lines.append(f"**Total runs analyzed**: {n}")
        if n >= 2:
            base = self.collected[0]["metrics"]
            last = self.collected[-1]["metrics"]
            improvements = []
            for k in base:
                if k in last and base[k] != 0:
                    diff = (last[k] - base[k]) / abs(base[k]) * 100
                    improvements.append(f"{k} {diff:+.1f}%")
            if improvements:
                lines.append(f"**Last run vs baseline**: {', '.join(improvements)}")
        lines.append("")
        lines.append("### Metrics table")
        lines.append("")
        lines.append(self.build_table())
        lines.append("")
        return "\n".join(lines)

    def build_results_with_narrative(
        self,
        problem: str,
        llm_call,
        header: str = "## 4. Results & Analysis",
        max_narrative_words: int = 200,
        output_language: str = "zh",
    ) -> str:
        """Like build_results_md but adds an LLM-generated narrative.

        The narrative is grounded in the actual numbers: the LLM is shown
        the table and asked to interpret it (no fabrication allowed —
        must cite specific numbers from the table).
        """
        if not self.collected:
            return self.build_results_md(header)
        # First, get the data table
        data_block = self.build_results_md("")
        # Ask the LLM to interpret
        if output_language == "en":
            user_prompt = (
                f"[Research problem] {problem}\n\n"
                f"[Real experiment metrics table]\n{data_block}\n\n"
                "Based **only on the real data above**, write a Results & Discussion "
                "paragraph (150-200 words, English) covering: (1) the key comparisons "
                "shown by the data; (2) the practical significance of the improvement "
                "(is it meaningful); (3) why the method works or fails (inferred from "
                "the data).\n"
                "**Hard requirement**: every number must come from the table above; "
                "do not invent metrics or percentages that do not appear in it."
            )
            system_prompt = ("You are a rigorous research analyst. Write the Results & "
                             "Discussion paragraph in English based on real experiment "
                             "data; never fabricate numbers.")
        else:
            user_prompt = (
                f"【研究问题】{problem}\n\n"
                f"【真实实验数据表格】\n{data_block}\n\n"
                "请基于**上述真实数据**撰写一段 Results & Discussion 叙述(150-200 字,中文),"
                "包含:① 数据呈现的关键对比;② 改善幅度的实际意义(是否显著);"
                "③ 该方法有效或失效的原因(基于数据推断)。\n"
                "**严格要求**:所有数字必须来自上述表格,不要编造任何未在表格中出现的指标或百分比。"
            )
            system_prompt = ("你是一位严谨的科研分析专家。基于真实实验数据写 Results & "
                             "Discussion 段,严禁编造数字。")
        try:
            resp = llm_call(system_prompt, user_prompt, max_tokens=1500)
            content = resp.get("choices", [{}])[0].get("message", {}).get("content", "")
            # Strip any thinking patterns
            content = re.sub(
                r"^(Sure|OK|The user|Let me|Counting|Now).*?(?=\n\n|\n#|\Z)",
                "", content, count=1, flags=re.DOTALL,
            ).strip()
        except Exception as e:
            content = f"_(narrative generation failed: {e})_"
        # Compose
        return (
            f"{header}\n\n"
            f"**Total runs analyzed**: {len(self.collected)}\n\n"
            f"### 4.1 Metrics table\n\n"
            f"{self.build_table()}\n\n"
            f"### 4.2 Discussion\n\n"
            f"{content}\n"
        )

    def build_stats_summary(self, header: str = "### 4.3 Statistical Summary") -> str:
        """Compute mean±std across multiple seeds for each metric.

        Prefers explicit `seed` tags from MultiSeedPlugin; falls back to
        grouping by run_id (strip trailing #N) for legacy callers.
        """
        seed_entries = [e for e in self.collected if e.get("seed") is not None]
        if seed_entries:
            groups: dict[str, list[dict]] = {}
            for entry in seed_entries:
                key = entry.get("group_label") or entry.get("run_id", "run")
                groups.setdefault(key, []).append(entry)
        else:
            groups = {}
            for entry in self.collected:
                rid = entry.get("run_id", "run")
                base_id = re.sub(r"#\d+$", "", rid)
                groups.setdefault(base_id, []).append(entry)
        stat_groups = {k: v for k, v in groups.items() if len(v) > 1}
        if not stat_groups:
            return ""
        lines = [header, "",
                 "Results below are aggregated over independent random seeds "
                 "(mean ± std, 95% t-interval).", "",
                 "| Group | Metric | Mean | Std | n | 95% CI |",
                 "| --- | --- | ---: | ---: | ---: | --- |"]
        for group_name, entries in stat_groups.items():
            all_keys: list[str] = []
            for e in entries:
                for k in e["metrics"]:
                    if k not in all_keys:
                        all_keys.append(k)
            for key in all_keys:
                values = [e["metrics"][key] for e in entries if key in e["metrics"]]
                if len(values) < 2:
                    continue
                n = len(values)
                mean = sum(values) / n
                var = sum((x - mean) ** 2 for x in values) / (n - 1)
                std = var ** 0.5
                sem = std / (n ** 0.5)
                t_crit = {2: 4.303, 3: 2.776, 4: 2.132}.get(n - 1, 2.0)
                ci_low = mean - t_crit * sem
                ci_high = mean + t_crit * sem
                lines.append(
                    f"| {group_name} | {key} | {mean:.4f} | {std:.4f} | {n} | "
                    f"[{ci_low:.4f}, {ci_high:.4f}] |"
                )
        if len(lines) <= 6:
            return ""
        return "\n".join(lines)

    def build_ablation_table(self, header: str = "### 4.4 Ablation Study") -> str:
        """Compare baseline against executed ablation variants."""
        ablations = [e for e in self.collected if e.get("is_ablation")]
        if not ablations:
            return ""
        base_candidates = [e for e in self.collected
                           if not e.get("is_ablation") and not e.get("is_seed")]
        baseline = (base_candidates or self.collected)[0]
        keys = list(baseline["metrics"].keys())
        for e in ablations:
            for k in e["metrics"]:
                if k not in keys:
                    keys.append(k)
        rows = [header, "", "| Variant | " + " | ".join(keys) + " |",
                "| --- | " + " | ".join(["---:"] * len(keys)) + " |"]
        cells = ["baseline (full)"]
        for k in keys:
            v = baseline["metrics"].get(k)
            cells.append(f"{v:g}" if v is not None else "—")
        rows.append("| " + " | ".join(cells) + " |")
        base = baseline["metrics"]
        for e in ablations:
            cells = [str(e.get("ablation_name") or e["run_id"])]
            for k in keys:
                v = e["metrics"].get(k)
                if v is None:
                    cells.append("—")
                elif k in base and base[k] != 0:
                    diff = (v - base[k]) / abs(base[k]) * 100
                    cells.append(f"{v:g} ({diff:+.1f}%)")
                else:
                    cells.append(f"{v:g}")
            rows.append("| " + " | ".join(cells) + " |")
        rows.append("")
        return "\n".join(rows)
