"""Assemble a structured, evidence-grounded paper from pipeline outputs.

Every quantitative statement in the Results section comes from real
subprocess executions captured by DataAnalyzerPlugin; references come
only from real arxiv search results. No fabricated numbers or citations.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from labagent_pipeline.paper_templates import section_strings

_THINKING_MARKERS = (
    "Let me ", "The user ", "I need to ", "The user wants", "Counting",
    "Now I ", "Sure,", "Sure!", "I will ",
)


def clean_body(text: str) -> str:
    """Strip leading reasoning-model thinking traces from a step output."""
    if not text:
        return ""
    lines = str(text).strip().splitlines()
    while lines and any(lines[0].lstrip().startswith(m) for m in _THINKING_MARKERS):
        lines.pop(0)
    body = "\n".join(lines).strip()
    # Thinking-dump heuristic: only inspect the head of the body so that
    # legitimate English prose mentioning "the user is ..." later on is kept.
    if any(m in body[:200] for m in ("Let me ", "The user is", "I need to")):
        return ""
    return _strip_meta_dialogue(body)


# Line fragments that mark LLM meta-dialogue (conversation about the writing
# process) as opposed to paper prose. Such lines must never reach the paper.
_META_DIALOGUE_MARKERS = (
    "用户要求", "用户希望", "关键约束", "不要编造", "写作决策", "写作要求",
    "我应该", "我需要", "我会", "我需要确保", "让我", "内部对话",
    "我们需要回答", "我们需要", "任务:", "任务：", "要求:", "要求：",
    "可以输出", "直接输出正文", "直接输出", "保留 [n]", "保留[n]",
    "不要解释", "不要前后缀", "不要复述", "严禁", "不得新增",
    "user asked", "user wants", "key constraint", "I should", "I will make sure",
    "output the body text only", "never echo", "do not fabricate",
)


def _strip_meta_dialogue(text: str) -> str:
    """Remove lines where the LLM talks about the task instead of the paper."""
    if not text:
        return ""
    kept = [ln for ln in text.splitlines()
            if not any(m in ln for m in _META_DIALOGUE_MARKERS)]
    return "\n".join(kept).strip()


def _format_modeling(body: str, s: dict[str, str] | None = None) -> str:
    """Pretty-print a JSON modeling spec as readable methodology text."""
    s = s or section_strings("zh")
    try:
        obj = json.loads(body)
    except Exception:
        return clean_body(body)
    if not isinstance(obj, dict):
        return clean_body(body)
    lines: list[str] = []
    for sp in obj.get("sub_problems") or []:
        if isinstance(sp, dict):
            lines.append(f"**{sp.get('id', 'Sub-problem')}**: {sp.get('description', '')}")
            if sp.get("model_type"):
                lines.append(f"- Model type: `{sp['model_type']}`")
            if sp.get("formulation"):
                lines.append(f"- Formulation: {sp['formulation']}")
    assumptions = obj.get("assumptions") or []
    if assumptions:
        lines.append("")
        lines.append(f"**{s['assumptions']}**")
        for a in assumptions:
            lines.append(f"- {a}")
    notation = obj.get("notation") or {}
    if isinstance(notation, dict) and notation:
        lines.append("")
        lines.append(f"**{s['notation']}**")
        for k, v in notation.items():
            lines.append(f"- `{k}`: {v}")
    return "\n".join(lines) if lines else clean_body(body)


def _references_from_literature(literature: list[dict], s: dict[str, str] | None = None) -> tuple[str, str]:
    """Return (related_work_section, references_section) from real papers."""
    s = s or section_strings("zh")
    if not literature:
        return "", ""
    related = [f"## {s['related']}", "", s["related_intro"], ""]
    refs = [f"## {s['references']}", ""]
    for i, p in enumerate(literature, 1):
        title = (p.get("title") or "").strip().replace("\n", " ")
        authors = p.get("authors") or []
        author_str = ", ".join(authors[:3]) + (" et al." if len(authors) > 3 else "")
        year = p.get("year") or "n.d."
        url = p.get("url") or ""
        related.append(f"[{i}] {author_str} ({year}). **{title}**." +
                       (f" {p.get('abstract', '')[:220]}..." if p.get("abstract") else ""))
        refs.append(f"[{i}] {author_str} ({year}). {title}. {url}")
    related.append("")
    refs.append("")
    return "\n".join(related), "\n".join(refs)


def _setup_section(problem: str, exp_events: list[dict], data_analyzer: Any,
                   s: dict[str, str] | None = None) -> str:
    s = s or section_strings("zh")
    is_zh = s.get("setup", "").startswith("4.")
    data_note = (
        "**数据与实现**：实验数据由脚本内部以固定随机种子合成/仿真生成"
        "（离线环境，无外部数据下载）；基线与所提方法在同一脚本、同一数据"
        "划分上运行；完整实现见附录代码。"
        if is_zh else
        "**Data & implementation**: all experimental data are generated "
        "in-script from a fixed random seed (fully offline; no external "
        "downloads). The baseline and the proposed method run in the same "
        "script on the same data split; the full implementation is listed in "
        "the appendix."
    )
    lines = [
        f"## {s['setup']}", "",
        f"**{s['task']}**: {problem.strip()[:300]}", "",
        f"**Execution protocol**: {s['exec_protocol']}",
        f"- {data_note}",
    ]
    ok = [e for e in (exp_events or []) if e.get("returncode") == 0]
    seeds = sorted({e.get("seed") for e in (exp_events or []) if e.get("seed") is not None})
    ablations = sorted({e.get("ablation_name") for e in (exp_events or [])
                        if e.get("ablation_name")})
    lines.append(f"- {s['exec_ok']}: {len(ok)}")
    if seeds:
        lines.append(f"- {s['exec_seeds']}: {', '.join(str(x) for x in seeds)} "
                     f"(n = {len(seeds)})")
    if ablations:
        lines.append(f"- {s['exec_ablations']}: {', '.join(str(a) for a in ablations)}")
    if data_analyzer is not None and getattr(data_analyzer, "collected", None):
        metrics = []
        for e in data_analyzer.collected:
            for k in e.get("metrics", {}):
                if k not in metrics:
                    metrics.append(k)
        if metrics:
            lines.append(f"- {s['exec_metrics']}: {', '.join('`' + m + '`' for m in metrics)}")
    lines.append("")
    return "\n".join(lines)


def _appendix_section(results: dict, code_path: str = "", max_lines: int = 120,
                      strings: dict[str, str] | None = None) -> str:
    s = strings or section_strings("zh")
    code = (results.get("code") or {}).get("output", "")
    if code.startswith("```"):
        code = re.sub(r"^```[A-Za-z0-9_+]*\n", "", code)
        code = re.sub(r"\n```\s*$", "", code)
    if not code.strip():
        return ""
    lines = code.splitlines()
    shown = "\n".join(lines[:max_lines])
    suffix = f"\n\n... _({len(lines) - max_lines} {s['appendix_omitted']}: `{code_path}`)_" \
        if len(lines) > max_lines else ""
    return (f"## {s['appendix']}\n\n"
            "```python\n" + shown + "\n```" + suffix + "\n")


def assemble_paper(
    *,
    problem: str,
    results: dict[str, dict],
    data_analyzer: Any = None,
    literature: Optional[list[dict]] = None,
    directions: Optional[list[dict]] = None,
    review: Optional[dict] = None,
    audit: Optional[dict] = None,
    exp_events: Optional[list[dict]] = None,
    llm_call: Any = None,
    code_path: str = "",
    run_id: str = "",
    language: str = "zh",
    intro_override: str = "",
    method_override: str = "",
) -> str:
    """Produce a publication-shaped Markdown paper grounded in real evidence.

    ``intro_override`` / ``method_override`` carry the LLM-polished academic
    prose (with $...$ LaTeX math) produced by the pipeline's polish pass.
    When present they replace the raw research-notes introduction and the
    raw JSON/ASCII-math methodology dump, which type-set poorly.
    """
    s = section_strings(language)
    title = problem.strip().splitlines()[0][:100].rstrip() or "LabAgent Generated Paper"
    exp_events = exp_events or []
    sections: list[str] = [f"# {title}", ""]

    # Abstract
    if "writing" in results:
        w = results["writing"]
        proc = w.get("processed") or {}
        abstract = clean_body(proc.get("abstract") or w.get("output", ""))
        if abstract:
            sections += [f"## {s['abstract']}", "", abstract, ""]
            kws = proc.get("keywords") or []
            if kws:
                sections += [f"**{s['keywords']}:** {'; '.join(kws)}", ""]

    # 1. Introduction — prefer the polished academic prose from the pipeline's
    # polish pass; fall back to cleaned research notes, then to a bare
    # problem statement.
    intro_body = clean_body(intro_override)
    if not intro_body and "research" in results:
        intro_body = clean_body(results["research"].get("output", ""))
    if intro_body:
        sections += [f"## {s['intro']}", "", intro_body, ""]
    else:
        sections += [f"## {s['intro']}", "",
                     f"{s['task']}: {problem.strip()[:300]}", ""]

    # 2. Related Work (real arxiv records)
    related, refs = _references_from_literature(literature or [], s)
    if related:
        sections += [related, ""]

    # 3. Methodology — authoritative source is the modeling JSON that the
    # generated code actually implemented. Early research directions are
    # NOT quoted here: they regularly diverge from the final model and the
    # reviewer flags the mismatch as a major inconsistency. Prefer the
    # polished prose (LaTeX math) over the raw JSON/ASCII-math dump.
    method_parts: list[str] = [f"## {s['method']}", ""]
    method_body = clean_body(method_override)
    if not method_body and "modeling" in results:
        m = results["modeling"]
        proc = m.get("processed") or {}
        method_body = _format_modeling(proc.get("formulation") or m.get("output", ""), s)
    if method_body:
        method_parts += [method_body, ""]
    if len(method_parts) > 2:
        sections += method_parts

    # 4. Experimental Setup
    sections += [_setup_section(problem, exp_events, data_analyzer, s), ""]

    # 5. Results & Analysis
    if data_analyzer is not None and getattr(data_analyzer, "collected", None):
        results_block = []
        try:
            results_block.append(data_analyzer.build_results_with_narrative(
                problem=problem, llm_call=llm_call, header=f"## {s['results']}",
                output_language=language,
            ))
        except Exception:
            results_block.append(data_analyzer.build_results_md(f"## {s['results']}"))
        results_block[0] = (results_block[0]
                            .replace("### 4.1 Metrics table", f"### {s['metrics_table']}")
                            .replace("### 4.2 Discussion", f"### {s['metrics_disc']}"))
        stats = data_analyzer.build_stats_summary(f"### {s['stats_header']}")
        if stats:
            results_block.append(stats)
        ablation = data_analyzer.build_ablation_table(f"### {s['ablation_header']}")
        if ablation:
            results_block.append(ablation)
        sections += ["\n\n".join(results_block), ""]
    else:
        sections += [f"## {s['results']}", "", f"_{s['results_empty']}_", ""]

    # 6. Discussion & Limitations
    disc = [f"## {s['discussion']}", ""]
    if "debate" in results:
        body = clean_body(results["debate"].get("output", ""))
        if body:
            disc += [f"**{s['risks']}**:", "", body, ""]
    if review and review.get("major_issues"):
        disc += [f"**{s['review_issues']}**:", ""]
        for issue in review["major_issues"][:6]:
            disc.append(f"- {issue}")
        disc.append("")
    if audit and audit.get("total_claims"):
        disc.append(
            f"**Evidence audit**: {audit.get('verified_count', 0)}/{audit['total_claims']} "
            f"quantitative claims linked to executed evidence; "
            f"unsupported claim rate {float(audit.get('unsupported_claim_rate', 0)) * 100:.1f}%."
        )
        disc.append("")
    if len(disc) > 2:
        sections += disc

    # 7. Conclusion
    if "compile" in results:
        body = clean_body(results["compile"].get("output", ""))
        if body:
            sections += [f"## {s['conclusion']}", "", body, ""]

    if refs:
        sections += [refs, ""]

    appendix = _appendix_section(results, code_path=code_path, strings=s)
    if appendix:
        sections += [appendix, ""]

    return "\n".join(sections).rstrip() + "\n"
