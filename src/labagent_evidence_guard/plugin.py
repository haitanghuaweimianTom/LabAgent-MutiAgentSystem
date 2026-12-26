"""
Scientific Evidence Guard Plugin Module
=======================================

Provides a Cordis-style lifecycle plugin (`EvidenceGuardPlugin`) that binds the
underlying `EvidenceGraph` (provenance, claim-evidence graph, drift detection)
to the agentic research pipeline's event bus.

Monitors:
  - `experiment/result`: Parses execution stdout for quantitative metrics and
    registers or updates `ExperimentEvidence`. Cascades drift detection to existing claims.
  - `step/end` (step == "writing"): Extracts candidate quantitative claims from paper Markdown,
    registers `PaperClaim` entities, binds them to empirical evidences, and audits validity.
  - `session/end`: Serializes `evidence_graph.json`, generates an interpretable
    Markdown audit report (`evidence_report.md`), and emits summary statistics.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

try:
    from labagent.plugin import Context
except ImportError:
    from src.labagent.plugin import Context

try:
    from src.models.evidence_registry import (
        ClaimType,
        EvidenceGraph,
        EvidenceStatus,
        ExperimentEvidence,
        LiteratureEvidence,
        PaperClaim,
        is_value_within_tolerance,
    )
except ImportError:
    from models.evidence_registry import (
        ClaimType,
        EvidenceGraph,
        EvidenceStatus,
        ExperimentEvidence,
        LiteratureEvidence,
        PaperClaim,
        is_value_within_tolerance,
    )

logger = logging.getLogger(__name__)

# Pattern to extract metric lines such as:
#   total_cost: 1250.0
#   accuracy = 0.92
#   cost_reduction: 12.5%
#   loss: 0.045
_METRIC_LINE_RE = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_\-\.]*)\s*[:=]\s*(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(%|[A-Za-z]+)?\s*$",
    re.MULTILINE,
)

# Pattern to extract inline key-value pairs (e.g. within log messages)
_INLINE_METRIC_RE = re.compile(
    r"(?:^|[\s,;\[\]])([A-Za-z_][A-Za-z0-9_\-\.]*)\s*[:=]\s*(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*(%|[A-Za-z]+)?",
)

# Common non-metric terms to ignore when parsing generic logs
_IGNORED_KEYS = {
    "epoch", "step", "iteration", "iter", "batch", "seed", "seed_id",
    "pid", "process", "thread", "device", "gpu", "version", "port",
}

# Common metric keywords used for heuristic claim detection
_METRIC_KEYWORDS = [
    "accuracy", "cost", "total_cost", "latency", "error", "loss", "mse", "mae",
    "reduction", "improvement", "score", "f1", "precision", "recall",
    "speedup", "runtime", "throughput", "reward", "return", "objective",
    "准确率", "成本", "总成本", "误差", "损失", "提升", "降低", "减少", "时延", "耗时",
]


def _parse_stdout_metrics(stdout: str) -> Dict[str, float]:
    """
    Extract metric key-value pairs from stdout.
    Supports both line-oriented 'metric: 1.23' output, inline logs,
    and single-line JSON metric dictionaries.
    """
    metrics: Dict[str, float] = {}
    if not stdout:
        return metrics

    # 1. Check for single-line JSON dumps
    for line in stdout.splitlines():
        trimmed = line.strip()
        if trimmed.startswith("{") and trimmed.endswith("}"):
            try:
                data = json.loads(trimmed)
                if isinstance(data, dict):
                    for k, v in data.items():
                        if isinstance(v, (int, float)) and not isinstance(v, bool):
                            metrics[k] = float(v)
            except Exception:
                pass

    # 2. Strict line-level matching
    for m in _METRIC_LINE_RE.finditer(stdout):
        key = m.group(1).strip()
        if key.lower() in _IGNORED_KEYS:
            continue
        val = float(m.group(2))
        metrics[key] = val

    # 3. If line matching found nothing, try inline pattern matching
    if not metrics:
        for m in _INLINE_METRIC_RE.finditer(stdout):
            key = m.group(1).strip()
            if key.lower() in _IGNORED_KEYS:
                continue
            val = float(m.group(2))
            metrics[key] = val

    return metrics


def _extract_text_from_payload(payload: Dict[str, Any]) -> str:
    """Extract paper text or manuscript Markdown from various payload conventions."""
    for key in ("paper_md", "paper_text", "output", "text", "content"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val

    result = payload.get("result")
    if isinstance(result, dict):
        for key in ("paper_md", "paper_text", "output", "text", "content"):
            val = result.get(key)
            if isinstance(val, str) and val.strip():
                return val
        proc = result.get("processed")
        if isinstance(proc, dict):
            for key in ("paper_md", "abstract", "text"):
                val = proc.get(key)
                if isinstance(val, str) and val.strip():
                    return val
    elif isinstance(result, str) and result.strip():
        return result

    return ""


def _extract_sentences(text: str) -> List[Tuple[str, str]]:
    """
    Split markdown text into (sentence, section_title) tuples.
    Tracks active section headers (e.g. ## Results).
    Splits on both English punctuation (. ! ?) and Chinese punctuation (。 ！？ ；).
    """
    sentences: List[Tuple[str, str]] = []
    current_section = "Manuscript"

    lines = text.splitlines()
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue

        # Header detection
        if stripped.startswith("#"):
            header_text = stripped.lstrip("#").strip()
            if header_text:
                current_section = header_text
            continue

        # Clean bullet points / blockquotes
        cleaned_line = re.sub(r"^[-*+]\s+|^>\s+", "", stripped).strip()
        if not cleaned_line:
            continue

        # Split into sentences:
        # Chinese punctuation (。！？；) splits even without spaces.
        # English punctuation (.!?) requires following space to avoid splitting 12.5 or v1.0.
        raw_chunks = re.split(r"(?<=[。！？；\n])\s*|(?<=[.!?])\s+", cleaned_line)
        for chunk in raw_chunks:
            s = chunk.strip()
            if len(s) >= 5:  # filter trivial fragments
                sentences.append((s, current_section))

    return sentences


def _extract_candidate_claims(
    text: str,
    registered_experiments: Dict[str, ExperimentEvidence],
) -> List[Dict[str, Any]]:
    """
    Extract candidate quantitative claims from paper text.
    Identifies sentences or clauses containing percentages (\\d+\\.?\\d*\\s*%),
    registered metric names, or metric keywords accompanied by numeric values.
    """
    candidates: List[Dict[str, Any]] = []
    seen_statements = set()

    all_registered_metrics = [exp.metric_name.lower() for exp in registered_experiments.values()]
    sentences = _extract_sentences(text)

    for sentence, section in sentences:
        lower_sentence = sentence.lower()

        # Check for registered metric names present in sentence
        matched_registered_metrics = [
            m for m in all_registered_metrics
            if (m in lower_sentence or m.replace("_", " ") in lower_sentence)
        ]

        # Check for generic metric keywords
        has_keyword = any(kw.lower() in lower_sentence for kw in _METRIC_KEYWORDS)

        # Check for percentage
        pct_matches = list(re.finditer(r"(\d+\.?\d*)\s*%", sentence))

        # Check for general numbers
        all_numbers = re.findall(r"\b\d+(?:\.\d+)?\b", sentence)

        # Case A: Explicit registered metrics mentioned in this sentence
        if matched_registered_metrics:
            for m_name in matched_registered_metrics:
                m_pattern = re.search(
                    rf"{re.escape(m_name)}[^\d]*?(-?\d+(?:\.\d+)?)",
                    sentence,
                    re.IGNORECASE,
                )
                exp_val = None
                if m_pattern:
                    exp_val = float(m_pattern.group(1))
                elif all_numbers:
                    matching_exps = [e for e in registered_experiments.values() if e.metric_name.lower() == m_name]
                    for num_str in all_numbers:
                        v = float(num_str)
                        if any(is_value_within_tolerance(e.metric_value, v, 0.05) for e in matching_exps):
                            exp_val = v
                            break
                    if exp_val is None:
                        exp_val = float(all_numbers[0])

                stmt_key = f"{sentence}_{m_name}"
                if stmt_key not in seen_statements:
                    seen_statements.add(stmt_key)
                    candidates.append({
                        "statement": sentence,
                        "section": section,
                        "expected_value": exp_val,
                        "claim_type": ClaimType.QUANTITATIVE_METRIC,
                        "target_metric": m_name,
                    })

        # Case B: Percentage matches not already covered
        if pct_matches:
            for pm in pct_matches:
                pct_val = float(pm.group(1))
                if any(c.get("expected_value") == pct_val for c in candidates if c["statement"] == sentence):
                    continue
                stmt_key = f"{sentence}_{pct_val}%"
                if stmt_key not in seen_statements:
                    seen_statements.add(stmt_key)
                    candidates.append({
                        "statement": sentence,
                        "section": section,
                        "expected_value": pct_val,
                        "claim_type": ClaimType.QUANTITATIVE_METRIC,
                        "target_metric": None,
                    })

        # Case C: Generic metric keywords with numbers (if neither A nor B matched)
        if not matched_registered_metrics and not pct_matches:
            if has_keyword and all_numbers:
                non_years = [n for n in all_numbers if not (len(n) == 4 and n.startswith("20"))]
                exp_val = float(non_years[0]) if non_years else float(all_numbers[0])
                if sentence not in seen_statements:
                    seen_statements.add(sentence)
                    candidates.append({
                        "statement": sentence,
                        "section": section,
                        "expected_value": exp_val,
                        "claim_type": ClaimType.QUANTITATIVE_METRIC,
                        "target_metric": None,
                    })
            elif has_keyword:
                if sentence not in seen_statements:
                    seen_statements.add(sentence)
                    candidates.append({
                        "statement": sentence,
                        "section": section,
                        "expected_value": None,
                        "claim_type": ClaimType.TREND_OBSERVATION,
                        "target_metric": None,
                    })

    return candidates


def _link_claim_to_evidences(
    claim: PaperClaim,
    graph: EvidenceGraph,
    tolerance: float,
    target_metric: Optional[str] = None,
) -> None:
    """
    Heuristically links an extracted claim to appropriate registered experiment evidences.
    Evaluates statement text against experiment IDs, metric names, and expected numerical values.
    Supports scaling alignment for percentages vs decimal ratios (e.g. 96.0% vs 0.96).
    """
    statement_lower = claim.statement.lower()

    for exp_id, exp in graph.experiments.items():
        metric_norm = exp.metric_name.lower()
        metric_spaced = metric_norm.replace("_", " ")

        # Match Criterion 1: Target metric specified or matched
        if target_metric and target_metric.lower() == metric_norm:
            if claim.expected_value is not None:
                if is_value_within_tolerance(exp.metric_value, claim.expected_value, tolerance):
                    graph.link_claim_to_experiment(claim.claim_id, exp_id)
                elif exp.metric_value <= 1.0 and claim.expected_value > 1.0 and is_value_within_tolerance(exp.metric_value * 100.0, claim.expected_value, tolerance):
                    claim.expected_value = exp.metric_value
                    graph.link_claim_to_experiment(claim.claim_id, exp_id)
                elif len(graph.experiments) == 1 or sum(1 for e in graph.experiments.values() if e.metric_name.lower() == metric_norm) == 1:
                    graph.link_claim_to_experiment(claim.claim_id, exp_id)
            else:
                graph.link_claim_to_experiment(claim.claim_id, exp_id)
            continue

        # Match Criterion 2: Explicit experiment ID in sentence
        if exp_id.lower() in statement_lower:
            graph.link_claim_to_experiment(claim.claim_id, exp_id)
            continue

        # Match Criterion 3: Metric name mentioned in sentence
        if metric_norm in statement_lower or metric_spaced in statement_lower:
            if claim.expected_value is not None:
                if is_value_within_tolerance(exp.metric_value, claim.expected_value, tolerance):
                    graph.link_claim_to_experiment(claim.claim_id, exp_id)
                elif exp.metric_value <= 1.0 and claim.expected_value > 1.0 and is_value_within_tolerance(exp.metric_value * 100.0, claim.expected_value, tolerance):
                    claim.expected_value = exp.metric_value
                    graph.link_claim_to_experiment(claim.claim_id, exp_id)
                elif len(graph.experiments) == 1 or sum(1 for e in graph.experiments.values() if e.metric_name.lower() == metric_norm) == 1:
                    graph.link_claim_to_experiment(claim.claim_id, exp_id)
            else:
                graph.link_claim_to_experiment(claim.claim_id, exp_id)
            continue

        # Match Criterion 4: Exact or near numerical match when expected_value is defined
        if claim.expected_value is not None:
            if is_value_within_tolerance(exp.metric_value, claim.expected_value, tolerance):
                graph.link_claim_to_experiment(claim.claim_id, exp_id)
            elif exp.metric_value <= 1.0 and claim.expected_value > 1.0 and is_value_within_tolerance(exp.metric_value * 100.0, claim.expected_value, tolerance):
                claim.expected_value = exp.metric_value
                graph.link_claim_to_experiment(claim.claim_id, exp_id)


def _build_markdown_report(graph: EvidenceGraph, tolerance: float) -> str:
    """Render a comprehensive, human-readable Markdown evidence audit report."""
    summary = graph.summary()
    total = summary["total_claims"]
    verified = summary["verified"]
    drifted = summary["drifted"]
    unverified = summary["unverified"]
    refuted = summary["refuted"]
    unsupported_rate = summary["unsupported_claim_rate"]

    lines = [
        "# 🔬 科学证据监管与主张核验报告 (Evidence Guard Verification Report)",
        "",
        "## 📊 审计摘要 (Audit Summary)",
        f"- **总主张数 (Total Claims)**: {total}",
        f"- **已通过核验 (Verified)**: {verified} ({(verified / total * 100) if total else 0:.1f}%)",
        f"- **发生数值漂移 (Drifted)**: {drifted} ({(drifted / total * 100) if total else 0:.1f}%)",
        f"- **未核验/缺乏支撑 (Unverified)**: {unverified} ({(unverified / total * 100) if total else 0:.1f}%)",
        f"- **被驳斥 (Refuted)**: {refuted}",
        f"- **无支撑主张率 (Unsupported Claim Rate)**: {unsupported_rate * 100:.2f}%",
        f"- **容许公差阈值 (Tolerance Threshold)**: {tolerance * 100:.1f}%",
        "",
        "---",
        "",
        "## 🔍 详细主张核验列表 (Claim Verification Breakdown)",
        "",
    ]

    # 1. Drifted Claims Table
    drifted_claims = [c for c in graph.claims.values() if c.evidence_status == EvidenceStatus.DRIFTED]
    lines.append("### ⚠️ 数值漂移主张 (Drifted Claims)")
    if drifted_claims:
        lines.append("| Claim ID | Section | Statement | Expected | Linked Evidence Observed | Tolerance | Status |")
        lines.append("|---|---|---|---|---|---|---|")
        for c in drifted_claims:
            obs_details = []
            for eid in c.experiment_refs:
                if eid in graph.experiments:
                    exp = graph.experiments[eid]
                    obs_details.append(f"{eid} ({exp.metric_name}: {exp.metric_value})")
            obs_str = "<br>".join(obs_details) if obs_details else "N/A"
            exp_val_str = f"{c.expected_value}" if c.expected_value is not None else "N/A"
            lines.append(f"| `{c.claim_id}` | {c.paper_section} | {c.statement} | {exp_val_str} | {obs_str} | {c.tolerance * 100:.1f}% | ⚠️ DRIFTED |")
    else:
        lines.append("_未检测到任何数值漂移主张 (No drifted claims detected)._")
    lines.append("")

    # 2. Verified Claims Table
    verified_claims = [c for c in graph.claims.values() if c.evidence_status == EvidenceStatus.VERIFIED]
    lines.append("### ✅ 已核验主张 (Verified Claims)")
    if verified_claims:
        lines.append("| Claim ID | Section | Statement | Expected | Linked Evidence | Status |")
        lines.append("|---|---|---|---|---|---|")
        for c in verified_claims:
            obs_details = []
            for eid in c.experiment_refs:
                if eid in graph.experiments:
                    exp = graph.experiments[eid]
                    obs_details.append(f"{eid} ({exp.metric_name}: {exp.metric_value})")
            for bkey in c.literature_refs:
                if bkey in graph.literature:
                    lit = graph.literature[bkey]
                    obs_details.append(f"Bib:{bkey} ({lit.title[:30]}...)")
            obs_str = "<br>".join(obs_details) if obs_details else "Verified"
            exp_val_str = f"{c.expected_value}" if c.expected_value is not None else "Qualitative"
            lines.append(f"| `{c.claim_id}` | {c.paper_section} | {c.statement} | {exp_val_str} | {obs_str} | ✅ VERIFIED |")
    else:
        lines.append("_暂无已核验主张 (No verified claims recorded)._")
    lines.append("")

    # 3. Unverified Claims Table
    unverified_claims = [c for c in graph.claims.values() if c.evidence_status == EvidenceStatus.UNVERIFIED]
    lines.append("### ❓ 未核验/无支撑主张 (Unverified / Unsupported Claims)")
    if unverified_claims:
        lines.append("| Claim ID | Section | Statement | Expected | Missing Evidence Reason | Status |")
        lines.append("|---|---|---|---|---|---|")
        for c in unverified_claims:
            exp_val_str = f"{c.expected_value}" if c.expected_value is not None else "N/A"
            lines.append(f"| `{c.claim_id}` | {c.paper_section} | {c.statement} | {exp_val_str} | No empirical or literature groundings found | ❓ UNVERIFIED |")
    else:
        lines.append("_所有主张均已获得充分支撑 (All claims are fully grounded)._")
    lines.append("")

    # 4. Registered Experiments Table
    lines.append("---")
    lines.append("")
    lines.append("## 🧪 登记实验证据目录 (Registered Experiment Evidences)")
    if graph.experiments:
        lines.append("| Experiment ID | Dataset | Metric Name | Metric Value | Std | Seeds | Git Commit |")
        lines.append("|---|---|---|---|---|---|---|")
        for exp in graph.experiments.values():
            seeds_str = ",".join(str(s) for s in exp.seeds) if exp.seeds else "—"
            std_str = f"{exp.metric_std:.4f}" if exp.metric_std is not None else "—"
            commit_str = exp.git_commit or "—"
            lines.append(f"| `{exp.experiment_id}` | {exp.dataset_name} | `{exp.metric_name}` | **{exp.metric_value}** | {std_str} | {seeds_str} | {commit_str} |")
    else:
        lines.append("_暂无登记实验证据 (No experiments recorded)._")
    lines.append("")

    return "\n".join(lines)


class EvidenceGuardPlugin:
    """
    Scientific Evidence Guard Plugin.

    Tracks empirical evidence from code executions, extracts candidate claims from
    paper drafting steps, binds claims to experimental metrics, cascades drift detection
    upon experiment updates, and delivers standardized audit reports.
    """

    name = "evidence_guard"
    inject: List[str] = []

    def __init__(
        self,
        out_dir: Optional[Union[Path, str]] = None,
        tolerance: float = 0.05,
    ) -> None:
        self._out_dir = Path(out_dir) if out_dir else None
        self.tolerance = tolerance
        self._graph = EvidenceGraph()
        self._ctx: Optional[Context] = None

        # State tracking
        self.verified_count: int = 0
        self.drifted_count: int = 0
        self.unverified_count: int = 0
        self.refuted_count: int = 0
        self.unsupported_claim_rate: float = 0.0
        self.total_claims: int = 0
        self.drifted_claims: List[str] = []
        self.last_audit: Dict[str, Any] = {}

    def get_graph(self) -> EvidenceGraph:
        """Access the underlying EvidenceGraph instance."""
        return self._graph

    def setup(self, ctx: Context) -> None:
        """Register listeners on the plugin event bus."""
        self._ctx = ctx
        if self._out_dir:
            self._out_dir.mkdir(parents=True, exist_ok=True)

        ctx.on("experiment/result", lambda p: self._on_experiment_result(p))
        ctx.on("step/end", lambda p: self._on_step_end(p))
        ctx.on("session/end", lambda p: self._on_session_end(p))
        logger.info("evidence-guard plugin initialized (tolerance=%.3f, out_dir=%s)", self.tolerance, self._out_dir)

    def _on_experiment_result(self, payload: Dict[str, Any]) -> None:
        """
        Handler for `experiment/result` event.
        Extracts quantitative metrics from successful execution stdout, registers
        or updates ExperimentEvidence, and cascades drift verification.
        """
        if payload.get("returncode", 0) != 0:
            return

        stdout = payload.get("stdout") or ""
        metrics = _parse_stdout_metrics(stdout)

        # Merge any explicitly provided metrics dictionary
        if "metrics" in payload and isinstance(payload["metrics"], dict):
            for k, v in payload["metrics"].items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    metrics[k] = float(v)

        # Support direct metric_name / metric_value in payload
        if "metric_name" in payload and "metric_value" in payload:
            try:
                metrics[str(payload["metric_name"])] = float(payload["metric_value"])
            except (ValueError, TypeError):
                pass

        if not metrics:
            return

        base_id = str(payload.get("experiment_id") or payload.get("run_id") or "EXP-001")
        dataset = str(payload.get("dataset_name") or payload.get("dataset") or "default_dataset")
        git_commit = payload.get("git_commit")
        script_path = payload.get("script_path")
        seeds = payload.get("seeds") or ([payload["seed"]] if "seed" in payload else [])
        snippet = stdout[:400] if stdout else None

        updated_drifted: List[str] = []

        # If a specific metric_name is requested by payload, prioritize it
        preferred_metric = payload.get("metric_name")
        single_metric = len(metrics) == 1 or preferred_metric in metrics

        for idx, (m_name, m_val) in enumerate(metrics.items()):
            # Determine experiment_id
            if single_metric:
                if preferred_metric and m_name != preferred_metric:
                    continue
                ev_id = base_id
            else:
                # Multiple metrics: register specific ID and ensure base_id alias for primary
                ev_id = f"{base_id}_{m_name}"

            ev = ExperimentEvidence(
                experiment_id=ev_id,
                dataset_name=dataset,
                metric_name=m_name,
                metric_value=m_val,
                seeds=seeds,
                git_commit=git_commit,
                script_path=script_path,
                raw_output_snippet=snippet,
                metric_std=payload.get("metric_std"),
                p_value=payload.get("p_value"),
                confidence_interval=payload.get("confidence_interval"),
            )

            is_update = ev.experiment_id in self._graph.experiments
            if is_update:
                drifted = self._graph.on_experiment_updated(ev)
                if drifted:
                    logger.warning("evidence_guard: experiment %s updated, drifted claims: %s", ev.experiment_id, drifted)
                    updated_drifted.extend(drifted)
            else:
                self._graph.add_experiment_evidence(ev)
                drifted = []

            # If this is the primary metric among multiples and base_id is not yet registered, register base_id
            if not single_metric and idx == 0 and base_id not in self._graph.experiments:
                primary_ev = ev.model_copy(update={"experiment_id": base_id})
                self._graph.add_experiment_evidence(primary_ev)

            # Emit evidence/updated event
            if self._ctx is not None:
                self._ctx.emit("evidence/updated", {
                    "experiment_id": ev.experiment_id,
                    "metric_name": ev.metric_name,
                    "metric_value": ev.metric_value,
                    "is_update": is_update,
                    "drifted_claims": drifted,
                })

        if updated_drifted:
            self.drifted_claims = list(set(self.drifted_claims + updated_drifted))
            summary = self._graph.summary()
            self._update_state_from_summary(summary)

    def _on_step_end(self, payload: Dict[str, Any]) -> None:
        """
        Handler for `step/end` event.
        When step == 'writing', extracts candidate quantitative claims from paper Markdown,
        registers claims in the graph, associates them with registered metrics, and executes audit.
        """
        if payload.get("step") != "writing":
            return

        text = _extract_text_from_payload(payload)
        if not text:
            logger.warning("evidence_guard: no manuscript text found in step/end payload")
            return

        candidate_data = _extract_candidate_claims(text, self._graph.experiments)

        # Track existing claims to guarantee idempotency
        existing_keys = {(c.statement, c.expected_value) for c in self._graph.claims.values()}

        for item in candidate_data:
            stmt = item["statement"]
            exp_val = item["expected_value"]
            claim_key = (stmt, exp_val)
            if claim_key in existing_keys:
                continue

            claim_id = f"CLAIM-{len(self._graph.claims) + 1:03d}"
            claim = PaperClaim(
                claim_id=claim_id,
                statement=stmt,
                claim_type=item["claim_type"],
                paper_section=item["section"],
                expected_value=exp_val,
                tolerance=self.tolerance,
            )
            self._graph.add_claim(claim)
            existing_keys.add(claim_key)

            # Heuristically bind to available empirical evidences
            _link_claim_to_evidences(
                claim,
                self._graph,
                self.tolerance,
                target_metric=item.get("target_metric"),
            )

        # Audit all registered claims
        audit_results = self._graph.verify_claims()
        summary = self._graph.summary()
        self._update_state_from_summary(summary, audit_results)

        if self._ctx is not None:
            self._ctx.emit("evidence/audit", self.last_audit)

        logger.info(
            "evidence_guard: audited %d claims (verified=%d, drifted=%d, unverified=%d, rate=%.2f%%)",
            self.total_claims,
            self.verified_count,
            self.drifted_count,
            self.unverified_count,
            self.unsupported_claim_rate * 100,
        )

    def _on_session_end(self, payload: Dict[str, Any]) -> None:
        """
        Handler for `session/end` event.
        Persists graph JSON, generates Markdown audit report, and emits evidence/summary event.
        """
        # Re-verify claims before finalizing
        audit_results = self._graph.verify_claims()
        summary = self._graph.summary()
        self._update_state_from_summary(summary, audit_results)

        target_dir = self._out_dir
        if target_dir is None:
            if payload.get("out_dir"):
                target_dir = Path(payload["out_dir"])
            elif payload.get("work_dir"):
                target_dir = Path(payload["work_dir"])

        graph_path: Optional[Path] = None
        report_path: Optional[Path] = None

        if target_dir is not None:
            target_dir = Path(target_dir)
            target_dir.mkdir(parents=True, exist_ok=True)

            graph_path = target_dir / "evidence_graph.json"
            self._graph.to_json(graph_path)

            report_path = target_dir / "evidence_report.md"
            report_text = _build_markdown_report(self._graph, self.tolerance)
            report_path.write_text(report_text, encoding="utf-8")
            logger.info("evidence_guard: persisted report to %s and graph to %s", report_path, graph_path)

        summary_event = {
            "summary": summary,
            "total_claims": self.total_claims,
            "verified_count": self.verified_count,
            "drifted_count": self.drifted_count,
            "unverified_count": self.unverified_count,
            "refuted_count": self.refuted_count,
            "unsupported_claim_rate": self.unsupported_claim_rate,
            "graph_path": str(graph_path) if graph_path else None,
            "report_path": str(report_path) if report_path else None,
        }

        if self._ctx is not None:
            self._ctx.emit("evidence/summary", summary_event)

    def _update_state_from_summary(
        self,
        summary: Dict[str, Any],
        results: Optional[Dict[str, EvidenceStatus]] = None,
    ) -> None:
        """Update internal plugin state variables."""
        self.total_claims = summary["total_claims"]
        self.verified_count = summary["verified"]
        self.drifted_count = summary["drifted"]
        self.unverified_count = summary["unverified"]
        self.refuted_count = summary["refuted"]
        self.unsupported_claim_rate = summary["unsupported_claim_rate"]
        self.drifted_claims = [
            cid for cid, c in self._graph.claims.items()
            if c.evidence_status == EvidenceStatus.DRIFTED
        ]
        self.last_audit = {
            "total_claims": self.total_claims,
            "verified_count": self.verified_count,
            "drifted_count": self.drifted_count,
            "unverified_count": self.unverified_count,
            "refuted_count": self.refuted_count,
            "unsupported_claim_rate": self.unsupported_claim_rate,
            "drifted_claims": self.drifted_claims,
            "results": results or {},
        }
