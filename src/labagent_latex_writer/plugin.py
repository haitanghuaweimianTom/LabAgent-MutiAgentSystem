"""LatexWriterPlugin - converts paper.md into a compilable ctexart .tex file.

Subscribes to `session/end`. Handles headings, Markdown tables, fenced code
blocks, inline code/bold, lists, figures and LaTeX escaping (math spans kept
raw). The final paper is emitted via `paper/latex`.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Optional

from labagent.plugin import Context

logger = logging.getLogger(__name__)

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$", re.MULTILINE)
_FENCE_RE = re.compile(r"^```([A-Za-z0-9_+-]*)\s*\n(.*?)^```\s*$", re.MULTILINE | re.DOTALL)
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$")


def _escape_latex(text: str) -> str:
    """Escape LaTeX special chars, but only when not inside $...$ math."""
    out = []
    in_math = False
    i = 0
    while i < len(text):
        c = text[i]
        if c == "$":
            in_math = not in_math
            out.append(c)
            i += 1
            continue
        if in_math:
            out.append(c)
            i += 1
            continue
        if c == "\\":
            out.append(r"\textbackslash{}")
        elif c == "&":
            out.append(r"\&")
        elif c == "%":
            out.append(r"\%")
        elif c == "#":
            out.append(r"\#")
        elif c == "_":
            out.append(r"\_")
        elif c == "{":
            out.append(r"\{")
        elif c == "}":
            out.append(r"\}")
        elif c == "~":
            out.append(r"\textasciitilde{}")
        elif c == "^":
            out.append(r"\textasciicircum{}")
        else:
            out.append(c)
        i += 1
    return "".join(out)


def _inline(text: str) -> str:
    """Escape inline text while preserving $math$, `code` and **bold**."""
    # Protect inline code first
    code_spans: list[str] = []

    def _save_code(m):
        code_spans.append(r"\texttt{" + _escape_latex(m.group(1)) + "}")
        return f"\x00CODE{len(code_spans) - 1}\x00"

    text = re.sub(r"`([^`]+)`", _save_code, text)
    # Escape everything else (math preserved by _escape_latex)
    text = _escape_latex(text)
    # Bold markers survive escaping; convert to \textbf{}
    text = re.sub(r"\*\*(.+?)\*\*", r"\\textbf{\1}", text)
    for idx, span in enumerate(code_spans):
        text = text.replace(f"\x00CODE{idx}\x00", span)
    return text


def _md_table_to_tex(lines: list[str]) -> str:
    """Convert a Markdown pipe table into a booktabs-style tabular."""
    rows = []
    for ln in lines:
        ln = ln.strip()
        if ln.startswith("|"):
            ln = ln[1:]
        if ln.endswith("|"):
            ln = ln[:-1]
        rows.append([c.strip() for c in ln.split("|")])
    if len(rows) < 2:
        return ""
    header = rows[0]
    body = rows[2:] if _TABLE_SEP_RE.match(lines[1]) else rows[1:]
    ncols = max(len(header), *(len(r) for r in body)) if body else len(header)
    colspec = "l" + "r" * max(0, ncols - 1)
    out = ["\\begin{table}[htbp]", "\\centering",
           f"\\begin{{tabular}}{{{colspec}}}", "\\hline"]
    out.append(" & ".join(_inline(c) for c in header) + r" \\")
    out.append("\\hline")
    for r in body:
        cells = list(r) + [""] * (ncols - len(r))
        out.append(" & ".join(_inline(c) for c in cells) + r" \\")
    out += ["\\hline", "\\end{tabular}", "\\end{table}", ""]
    return "\n".join(out)


def _md_to_tex_sections(md: str) -> str:
    """Convert markdown headings to \\section/\\subsection commands."""
    def repl(m):
        level = len(m.group(1))
        title = _inline(m.group(2).strip())
        if level == 1:
            return f"\\title{{{title}}}\n\\maketitle\n"
        elif level == 2:
            return f"\\section*{{{title}}}\n\\addcontentsline{{toc}}{{section}}{{{title}}}\n"
        elif level == 3:
            return f"\\subsection*{{{title}}}\n"
        else:
            return f"\\subsubsection*{{{title}}}\n"
    return _HEADING_RE.sub(repl, md)


def markdown_to_latex(paper_md: str, run_id: str = "run", template: str = "generic-cn") -> str:
    """Render Markdown paper into a complete LaTeX document for the template."""
    from labagent_pipeline.paper_templates import get_template
    tpl = get_template(template)
    text = paper_md or ""
    # Extract fenced code blocks into placeholders before line processing
    blocks: list[str] = []

    def _save_fence(m):
        blocks.append(m.group(2).rstrip("\n"))
        return f"\x00FENCE{len(blocks) - 1}\x00"

    text = _FENCE_RE.sub(_save_fence, text)

    # Convert display-math blocks into placeholders BEFORE any escaping. The
    # escape pass only protects single-$ spans; a `$$...$$` or `\[...\]` block
    # would otherwise have its LaTeX commands escaped into literal text.
    display: list[str] = []

    def _save_display(m):
        body = (m.group("body") or "").strip()
        display.append(body)
        return f"\x00DISP{len(display) - 1}\x00"

    text = re.sub(
        r"\$\$\s*(?P<body>.*?)\$\$", _save_display, text, flags=re.DOTALL)
    text = re.sub(
        r"\\\\\[\s*(?P<body>.*?)\\\\\]", _save_display, text, flags=re.DOTALL)

    lines = text.splitlines()
    out: list[str] = []
    i = 0
    in_list: Optional[str] = None
    title_emitted = False
    while i < len(lines):
        ln = lines[i]
        fence_m = re.fullmatch(r"\x00FENCE(\d+)\x00", ln.strip())
        if fence_m:
            if in_list:
                out.append(f"\\end{{{in_list}}}")
                in_list = None
            out += ["\\begin{verbatim}", blocks[int(fence_m.group(1))], "\\end{verbatim}", ""]
            i += 1
            continue
        # Table block
        if ln.strip().startswith("|") and i + 1 < len(lines) and (
            lines[i + 1].strip().startswith("|") and _TABLE_SEP_RE.match(lines[i + 1])
        ):
            if in_list:
                out.append(f"\\end{{{in_list}}}")
                in_list = None
            j = i
            tlines = []
            while j < len(lines) and lines[j].strip().startswith("|"):
                tlines.append(lines[j])
                j += 1
            out.append(_md_table_to_tex(tlines))
            i = j
            continue
        # Horizontal rule
        if re.fullmatch(r"\s*---+\s*", ln):
            if in_list:
                out.append(f"\\end{{{in_list}}}")
                in_list = None
            i += 1
            continue
        # Heading
        h = _HEADING_RE.match(ln)
        if h:
            if in_list:
                out.append(f"\\end{{{in_list}}}")
                in_list = None
            level = len(h.group(1))
            title = _inline(h.group(2).strip())
            if level == 1:
                # Only the first level-1 heading becomes the paper title;
                # later ones (e.g. inside step outputs) degrade to sections.
                if not title_emitted:
                    title_emitted = True
                    out.append("\\maketitle")
                else:
                    out.append(f"\\section*{{{title}}}")
            elif level == 2:
                out.append(f"\\section*{{{title}}}")
                out.append(f"\\addcontentsline{{toc}}{{section}}{{{title}}}")
            elif level == 3:
                out.append(f"\\subsection*{{{title}}}")
            else:
                out.append(f"\\subsubsection*{{{title}}}")
            out.append("")
            i += 1
            continue
        # Lists
        bullet = re.match(r"^\s*[-*+]\s+(.*)$", ln)
        numbered = re.match(r"^\s*\d+\.\s+(.*)$", ln)
        if bullet or numbered:
            env = "itemize" if bullet else "enumerate"
            item = bullet.group(1) if bullet else numbered.group(1)
            if in_list != env:
                if in_list:
                    out.append(f"\\end{{{in_list}}}")
                out.append(f"\\begin{{{env}}}")
                in_list = env
            out.append(f"\\item {_inline(item)}")
            i += 1
            continue
        # Figure: ![caption](path)
        fig = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)\s*$", ln.strip())
        if fig:
            if in_list:
                out.append(f"\\end{{{in_list}}}")
                in_list = None
            caption, path = _inline(fig.group(1)), fig.group(2)
            out += ["\\begin{figure}[htbp]", "\\centering",
                    f"\\includegraphics[width=0.8\\linewidth]{{{_escape_latex(path)}}}",
                    f"\\caption{{{caption}}}", "\\end{figure}", ""]
            i += 1
            continue
        if in_list and not ln.strip():
            out.append(f"\\end{{{in_list}}}")
            in_list = None
            i += 1
            continue
        if not ln.strip():
            i += 1
            continue
        out.append(_inline(ln.strip()))
        i += 1
    if in_list:
        out.append(f"\\end{{{in_list}}}")

    title = "LabAgent Generated Paper"
    tm = re.search(r"^#\s+(.+)$", paper_md or "", re.MULTILINE)
    if tm:
        title = tm.group(1).strip()
    preamble_lines = [tpl["documentclass"], *tpl["packages"]]
    preamble_lines += [
        f"\\title{{{_inline(title)}}}",
        f"\\author{{{tpl['author']}}}",
    ]
    if tpl.get("toc", True):
        preamble_lines.append(r"\date{\today}")
    preamble_lines += [
        "",
        r"\begin{document}",
        f"% Run: {run_id}  Template: {template}",
    ]
    if tpl.get("toc", True):
        preamble_lines.append(r"\tableofcontents")
    preamble_lines.append("")
    preamble = "\n".join(preamble_lines)
    body_out = "\n".join(out)
    # Restore display-math placeholders as proper LaTeX display blocks.
    for n, body in enumerate(display):
        body_out = body_out.replace(
            f"\x00DISP{n}\x00", "\n\\[\n" + body + "\n\\]\n")
    return preamble + body_out + "\n\\end{document}\n"


class LatexWriterPlugin:
    name = "latex_writer"
    inject = []

    def __init__(self, out_dir: Path | str = None, template: str = "generic-cn") -> None:
        self._out_dir = Path(out_dir) if out_dir else None
        self._template = template
        self._ctx: Optional[Context] = None

    def setup(self, ctx: Context) -> None:
        self._ctx = ctx
        ctx.on("session/end", lambda p: self._on_session_end(p))
        logger.info("latex-writer plugin: ready")

    def _on_session_end(self, payload: dict[str, Any]) -> None:
        paper = payload.get("paper_md") or payload.get("paper") or ""
        if not paper:
            return
        run_id = payload.get("run_id", "run")
        template = payload.get("template") or self._template
        tex = self._render(paper, run_id=run_id, template=template)
        out_dir = self._out_dir
        if out_dir is None:
            paper_path = payload.get("paper_path")
            if paper_path:
                out_dir = Path(paper_path).parent
            else:
                out_dir = Path.cwd() / ".latex"
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        tex_path = out_dir / f"{run_id}.tex"
        tex_path.write_text(tex, encoding="utf-8")
        if self._ctx is not None:
            self._ctx.emit("paper/latex", {"run_id": run_id, "tex": tex, "path": str(tex_path)})

    def _render(self, paper_md: str, run_id: str = "run", template: str = "generic-cn") -> str:
        return markdown_to_latex(paper_md, run_id=run_id, template=template)
