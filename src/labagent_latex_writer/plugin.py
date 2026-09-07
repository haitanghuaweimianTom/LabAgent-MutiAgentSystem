"""LatexWriterPlugin - converts paper.md to a compilable .tex file.

Subscribes to `session/end`. If the payload contains a `paper_md`, writes
`{run_id}.tex` next to it, using ctexart (Chinese-friendly) and escaping
LaTeX-special characters. Emits `paper/latex` with the rendered text.

This is the final "shipping" step: the paper.md is human-readable but
papers have to be in LaTeX for conferences. The plugin does not run
pdflatex itself — that's done separately if a TeX distribution is
available.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Optional

from labagent.plugin import Context

logger = logging.getLogger(__name__)

# Order matters: backslash MUST come first
_LATEX_ESCAPES = [
    ("\\", r"\textbackslash{}"),
    ("&", r"\&"),
    ("%", r"\%"),
    ("$", r"\$"),
    ("#", r"\#"),
    ("_", r"\_"),
    ("{", r"\{"),
    ("}", r"\}"),
    ("~", r"\textasciitilde{}"),
    ("^", r"\textasciicircum{}"),
]


def _escape_latex(text: str) -> str:
    """Escape LaTeX special chars, but only when not inside $...$ math.

    Within $...$ math regions we keep content raw (the user knows it's
    math). Outside, we escape \\ & % $ # _ { } ~ ^.
    """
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
        # Outside math: escape
        if c == "\\":
            out.append(r"\textbackslash{}")
        elif c == "&":
            out.append(r"\&")
        elif c == "%":
            out.append(r"\%")
        elif c == "$":
            out.append(r"\$")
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


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$", re.MULTILINE)


def _md_to_tex_sections(md: str) -> str:
    """Convert markdown headings to \\section{...} / \\subsection{...} etc."""
    def repl(m):
        level = len(m.group(1))
        title = m.group(2).strip()
        title = _escape_latex(title)
        if level == 1:
            return f"\\title{{{title}}}\n\\maketitle\n"
        elif level == 2:
            return f"\\section*{{{title}}}\n\\addcontentsline{{toc}}{{section}}{{{title}}}\n"
        elif level == 3:
            return f"\\subsection*{{{title}}}\n"
        else:
            return f"\\subsubsection*{{{title}}}\n"
    return _HEADING_RE.sub(repl, md)


class LatexWriterPlugin:
    name = "latex_writer"
    inject = []

    def __init__(self, out_dir: Path | str = None) -> None:
        self._out_dir = Path(out_dir) if out_dir else None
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
        tex = self._render(paper, run_id=run_id)
        # Where to write?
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

    def _render(self, paper_md: str, run_id: str = "run") -> str:
        body = _md_to_tex_sections(paper_md)
        # Drop the converted headings from body, keep paragraphs only
        # The conversion already replaced headings with \section*{} etc,
        # so what remains is the original non-heading text. Escape it.
        # We re-apply escape only on non-heading text.
        # But our regex only matches headings, so rest is unchanged. Escape the rest.
        # To keep it simple: re-process the original md, keeping headings
        # escaped and the rest too.
        plain_text = re.sub(r"^#{1,6}\s+.*$", "", paper_md, flags=re.MULTILINE)
        plain_tex = _escape_latex(plain_text)
        # Merge: take converted headings + plain_tex; trust that the
        # substitution above only modified the heading lines.
        body = _md_to_tex_sections(paper_md) + "\n" + plain_tex
        return (
            r"\documentclass[11pt,a4paper]{ctexart}" + "\n"
            r"\usepackage{amsmath,amssymb}" + "\n"
            r"\usepackage{graphicx}" + "\n"
            r"\usepackage{hyperref}" + "\n"
            r"\usepackage[margin=1in]{geometry}" + "\n"
            r"\title{LabAgent Generated Paper}" + "\n"
            r"\author{LabAgent}" + "\n"
            r"\date{\today}" + "\n\n"
            r"\begin{document}" + "\n"
            f"% Run: {run_id}\n"
            + body
            + "\n\\end{document}\n"
        )
