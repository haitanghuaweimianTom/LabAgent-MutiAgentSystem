"""Tests for labagent_latex_writer plugin."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin import Context


def test_latex_writer_emits_tex_on_session_end(tmp_path):
    from labagent.plugin.context import Context
    from labagent_latex_writer.plugin import LatexWriterPlugin
    captured = []
    ctx = Context()
    p = LatexWriterPlugin(out_dir=tmp_path)
    p.setup(ctx)
    ctx.on("paper/latex", lambda r: captured.append(r))
    paper = (
        "# Title: Bike Sharing Optimization\n\n"
        "## Abstract\n\nWe propose a new method.\n\n"
        "## 1. Introduction\n\nBike sharing is important."
    )
    ctx.emit("session/end", {"run_id": "r1", "paper_md": paper})
    assert len(captured) == 1
    tex = captured[0]["tex"]
    assert "\\documentclass" in tex
    assert "\\begin{document}" in tex
    assert "Bike Sharing" in tex or "Bike sharing" in tex
    # File written
    tex_file = tmp_path / "r1.tex"
    assert tex_file.exists()


def test_latex_writer_escapes_special_chars():
    from labagent_latex_writer.plugin import LatexWriterPlugin
    paper = (
        "# Title 100% & #1\n\n"
        "## Abstract\n\nWe use A_B and X^2 carefully."
    )
    tex = LatexWriterPlugin()._render(paper, run_id="r2")
    # % must be escaped
    assert "100\\%" in tex
    # & must be escaped
    assert "\\&" in tex
    # # must be escaped
    assert "\\#1" in tex
    # _ must be escaped to \_
    assert "A\\_B" in tex
    # ^ outside math → \textasciicircum{}
    assert "X\\textasciicircum{}2" in tex


def test_latex_writer_includes_unicode_section():
    from labagent_latex_writer.plugin import LatexWriterPlugin
    paper = "# Title\n\n## 摘要\n\n我们的研究。"
    tex = LatexWriterPlugin()._render(paper, run_id="r3")
    # Use ctexart to handle Chinese
    assert "ctexart" in tex
    assert "我们" in tex


def test_latex_writer_handles_empty_paper():
    from labagent.plugin.context import Context
    from labagent_latex_writer.plugin import LatexWriterPlugin
    captured = []
    ctx = Context()
    p = LatexWriterPlugin(out_dir=Path("/tmp/_latex_test"))
    p.setup(ctx)
    ctx.on("paper/latex", lambda r: captured.append(r))
    ctx.emit("session/end", {"run_id": "r4", "paper_md": ""})
    # No emit if empty
    assert captured == []
