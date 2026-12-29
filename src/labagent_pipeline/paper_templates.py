"""Conference paper template registry for the LabAgent paper pipeline.

Each template describes the LaTeX preamble, required external style files and
the output language. Style files live in ``templates/styles/`` (vendored from
the official conference distributions) and are copied next to the generated
.tex before compilation.
"""

from __future__ import annotations

import shutil
from pathlib import Path

_STYLES_DIR = Path(__file__).resolve().parents[2] / "templates" / "styles"

# Section header strings per output language. Chinese is the default so the
# existing ctexart output keeps its shape; English is used by conference
# templates (ICLR / NeurIPS / ACL).
SECTION_STRINGS: dict[str, dict[str, str]] = {
    "zh": {
        "abstract": "Abstract",
        "keywords": "Keywords",
        "intro": "1. Introduction",
        "related": "2. Related Work",
        "related_intro": ("以下近期文献检索自 arXiv，作为 gap 分析依据；"
                          "每条均引用真实记录。"),
        "method": "3. Methodology",
        "selected_direction": "选定研究方向",
        "assumptions": "Assumptions",
        "notation": "Notation",
        "setup": "4. Experimental Setup",
        "task": "Task",
        "exec_protocol": ("生成的 Python 程序在隔离子进程中以固定时限执行；"
                          "所有指标均解析自程序真实 stdout，不由语言模型手工给出。"),
        "exec_ok": "成功执行次数",
        "exec_seeds": "随机种子",
        "exec_ablations": "消融变体",
        "exec_metrics": "提取指标",
        "results": "5. Results & Analysis",
        "results_empty": ("未捕获成功的实验运行；定量结果不可用。"),
        "metrics_table": "5.1 Metrics table",
        "metrics_disc": "5.2 Discussion",
        "stats_header": "5.3 Statistical Significance",
        "ablation_header": "5.4 Ablation Study",
        "discussion": "6. Discussion & Limitations",
        "risks": "Identified risks",
        "review_issues": "Reviewer feedback (major issues)",
        "conclusion": "7. Conclusion",
        "references": "References",
        "appendix": "Appendix A. Implementation",
        "appendix_omitted": "lines omitted; full script",
    },
    "en": {
        "abstract": "Abstract",
        "keywords": "Keywords",
        "intro": "Introduction",
        "related": "Related Work",
        "related_intro": ("The following recent publications were retrieved from arXiv "
                          "and used as the basis for gap analysis; each is cited by "
                          "its real record."),
        "method": "Methodology",
        "selected_direction": "Selected research direction",
        "assumptions": "Assumptions",
        "notation": "Notation",
        "setup": "Experimental Setup",
        "task": "Task",
        "exec_protocol": ("The generated Python program is executed in an isolated "
                          "subprocess with a fixed wall-clock timeout. All reported "
                          "metrics are parsed from the program's actual stdout; no "
                          "metric is manually supplied by the language model."),
        "exec_ok": "Successful executions",
        "exec_seeds": "Random seeds",
        "exec_ablations": "Ablation variants",
        "exec_metrics": "Metrics extracted",
        "results": "Results & Analysis",
        "results_empty": ("No successful experiment runs were captured; "
                          "quantitative results are unavailable."),
        "metrics_table": "Metrics table",
        "metrics_disc": "Discussion",
        "stats_header": "Statistical Significance",
        "ablation_header": "Ablation Study",
        "discussion": "Discussion & Limitations",
        "risks": "Identified risks",
        "review_issues": "Reviewer feedback (major issues)",
        "conclusion": "Conclusion",
        "references": "References",
        "appendix": "Appendix A. Implementation",
        "appendix_omitted": "lines omitted; full script",
    },
}

CONFERENCE_TEMPLATES: dict[str, dict] = {
    # Default: Chinese lab-report style paper (existing behaviour).
    "generic-cn": {
        "language": "zh",
        "description": "ctexart 中文通用模板（默认）",
        "documentclass": r"\documentclass[11pt,a4paper]{ctexart}",
        "packages": [
            r"\usepackage{amsmath,amssymb}",
            r"\usepackage{graphicx}",
            r"\usepackage{hyperref}",
            r"\usepackage[margin=1in]{geometry}",
            r"\usepackage{booktabs}",
        ],
        "styles": [],
        "toc": True,
        "author": "LabAgent",
    },
    # International Conference on Learning Representations.
    "iclr2026": {
        "language": "en",
        "description": "ICLR 2026 official style",
        "documentclass": r"\documentclass{article}",
        "packages": [
            r"\usepackage{iclr2026_conference}",
            r"\usepackage{times}",
            r"\usepackage{amsmath,amssymb}",
            r"\usepackage{graphicx}",
            r"\usepackage{booktabs}",
            r"\usepackage{hyperref}",
        ],
        "styles": ["iclr2026_conference.sty", "fancyhdr.sty", "natbib.sty"],
        "toc": False,
        "author": "Anonymous Authors",
    },
    # Conference on Neural Information Processing Systems.
    "neurips2026": {
        "language": "en",
        "description": "NeurIPS 2026 official style (final mode)",
        "documentclass": r"\documentclass{article}",
        "packages": [
            r"\usepackage[final]{neurips_2026}",
            r"\usepackage{times}",
            r"\usepackage{amsmath,amssymb}",
            r"\usepackage{graphicx}",
            r"\usepackage{booktabs}",
            r"\usepackage{hyperref}",
        ],
        "styles": ["neurips_2026.sty"],
        "toc": False,
        "author": "Anonymous Authors",
    },
    # Annual Meeting of the Association for Computational Linguistics.
    "acl": {
        "language": "en",
        "description": "ACL official style (two-column)",
        "documentclass": r"\documentclass[11pt]{article}",
        "packages": [
            r"\usepackage{acl}",
            r"\usepackage{times}",
            r"\usepackage{amsmath,amssymb}",
            r"\usepackage{graphicx}",
            r"\usepackage{booktabs}",
            r"\usepackage{hyperref}",
        ],
        "styles": ["acl.sty"],
        "toc": False,
        "author": "Anonymous Authors",
    },
}


def get_template(name: str) -> dict:
    """Return a template config; unknown names raise ValueError listing valid ids."""
    if name not in CONFERENCE_TEMPLATES:
        raise ValueError(
            f"Unknown template {name!r}; valid: {sorted(CONFERENCE_TEMPLATES)}"
        )
    return CONFERENCE_TEMPLATES[name]


def section_strings(language: str) -> dict[str, str]:
    """Return section-header strings for the template language."""
    return SECTION_STRINGS.get(language) or SECTION_STRINGS["zh"]


def copy_style_files(template_name: str, tex_dir: Path) -> dict:
    """Copy the template's vendored style files next to the .tex.

    Returns {"copied": [...], "missing": [...]} — missing files are reported
    so the caller can warn; compilation itself may still succeed if the style
    is installed system-wide (TeX Live ships natbib/fancyhdr, for instance).
    """
    tpl = get_template(template_name)
    tex_dir = Path(tex_dir)
    tex_dir.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    missing: list[str] = []
    for fname in tpl.get("styles", []):
        src = _STYLES_DIR / fname
        dst = tex_dir / fname
        if src.exists():
            shutil.copy2(src, dst)
            copied.append(fname)
        elif not dst.exists():
            missing.append(fname)
    return {"copied": copied, "missing": missing}
