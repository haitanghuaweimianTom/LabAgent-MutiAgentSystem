"""Tests for conference paper template support.

Covers: template registry integrity, latex preamble switching, bilingual
section headers in the assembled paper, style-file copying and (when
xelatex is available) an end-to-end compile of an ICLR-style paper.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from labagent_pipeline.paper_assembler import assemble_paper
from labagent_pipeline.paper_templates import (
    CONFERENCE_TEMPLATES,
    copy_style_files,
    get_template,
    section_strings,
)
from labagent_latex_writer.plugin import markdown_to_latex


# ----- registry integrity -----

def test_registry_has_expected_templates():
    assert {"generic-cn", "iclr2026", "neurips2026", "acl"} <= set(CONFERENCE_TEMPLATES)


@pytest.mark.parametrize("name", sorted(CONFERENCE_TEMPLATES))
def test_registry_entries_are_complete(name):
    tpl = CONFERENCE_TEMPLATES[name]
    assert tpl["language"] in ("zh", "en")
    assert tpl["documentclass"].startswith("\\documentclass")
    assert isinstance(tpl["packages"], list) and tpl["packages"]
    assert isinstance(tpl["styles"], list)
    assert tpl["author"]


def test_unknown_template_raises():
    with pytest.raises(ValueError):
        get_template("nosuchconf")


# ----- latex preamble switching -----

SAMPLE_MD = "# Sample Paper\n\n## Abstract\n\nThis paper does X.\n\n## 1. Introduction\n\nBody text.\n"


def test_generic_cn_uses_ctexart_and_toc():
    tex = markdown_to_latex(SAMPLE_MD, run_id="t", template="generic-cn")
    assert "{ctexart}" in tex
    assert "\\tableofcontents" in tex
    assert "\\section*{Abstract}" in tex


def test_iclr_template_preamble():
    tex = markdown_to_latex(SAMPLE_MD, run_id="t", template="iclr2026")
    assert "\\usepackage{iclr2026_conference}" in tex
    assert "{ctexart}" not in tex
    assert "\\tableofcontents" not in tex
    assert "Anonymous Authors" in tex


def test_neurips_and_acl_preambles():
    tex_n = markdown_to_latex(SAMPLE_MD, run_id="t", template="neurips2026")
    assert "\\usepackage[final]{neurips_2026}" in tex_n
    tex_a = markdown_to_latex(SAMPLE_MD, run_id="t", template="acl")
    assert "\\usepackage{acl}" in tex_a


# ----- bilingual assembly -----

def _fake_results() -> dict:
    return {
        "research": {"output": "We study the problem of X and position it in context."},
        "writing": {"output": "We propose a method with measurable gains.",
                    "processed": {"abstract": "Short abstract.", "keywords": ["a", "b"]}},
        "compile": {"output": "Conclusion sentence."},
        "code": {"output": "```python\nprint('hello')\n```"},
    }


def test_assemble_zh_default_is_numbered():
    paper = assemble_paper(problem="测试问题", results=_fake_results())
    assert "## 1. Introduction" in paper
    assert "## 5. Results & Analysis" in paper
    assert "## Appendix A. Implementation" in paper


def test_assemble_english_sections():
    paper = assemble_paper(problem="Sample problem", results=_fake_results(), language="en")
    assert "## Abstract" in paper
    assert "## Introduction" in paper
    assert "## Experimental Setup" in paper
    assert "## Conclusion" in paper
    assert "## 1. Introduction" not in paper


def test_section_strings_complete():
    for lang in ("zh", "en"):
        strings = section_strings(lang)
        for key in ("abstract", "intro", "related", "method", "setup", "results",
                    "discussion", "conclusion", "references", "appendix"):
            assert strings[key]


# ----- style file copying -----

def test_copy_style_files_generic_cn_noop(tmp_path):
    info = copy_style_files("generic-cn", tmp_path)
    assert info["copied"] == [] and info["missing"] == []


def test_copy_style_files_iclr(tmp_path):
    info = copy_style_files("iclr2026", tmp_path)
    expected = get_template("iclr2026")["styles"]
    copied_or_present = [f for f in expected if (tmp_path / f).exists()]
    # Every style must be either copied from templates/styles or reported missing.
    assert sorted(info["copied"] + info["missing"]) == sorted(expected)
    assert sorted(info["copied"]) == sorted(copied_or_present)


# ----- optional end-to-end compile with a real conference style -----

def _has_xelatex() -> bool:
    return shutil.which("xelatex") is not None


@pytest.mark.skipif(not _has_xelatex(), reason="xelatex not installed")
def test_iclr_paper_compiles(tmp_path):
    info = copy_style_files("iclr2026", tmp_path)
    if info["missing"]:
        pytest.skip(f"vendored styles missing: {info['missing']}")
    tex = markdown_to_latex(SAMPLE_MD, run_id="t", template="iclr2026")
    tex_path = tmp_path / "t.tex"
    tex_path.write_text(tex, encoding="utf-8")
    import subprocess
    proc = subprocess.run(
        ["xelatex", "-interaction=nonstopmode", "-halt-on-error", "t.tex"],
        cwd=tmp_path, capture_output=True, text=True, timeout=180,
    )
    assert proc.returncode == 0, (proc.stdout or "")[-1500:]
    assert (tmp_path / "t.pdf").exists()
