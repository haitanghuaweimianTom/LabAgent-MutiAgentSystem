"""Unit tests for Tectonic LaTeX compiler, templates, syntax healing, and mock fallback."""

import subprocess
import time
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from src.tools.tectonic_compiler import (
    CompileResult,
    CompileStatus,
    TectonicCompiler,
    _generate_minimal_valid_pdf,
)


def test_check_tectonic_available():
    """Test tectonic availability check and PATH detection."""
    # When tectonic is not in PATH
    compiler_no_tectonic = TectonicCompiler(tectonic_path="/nonexistent/binary/tectonic", mock_mode=False)
    assert compiler_no_tectonic.check_tectonic_available() is False

    # When tectonic binary exists and executes --version successfully
    compiler = TectonicCompiler(tectonic_path="tectonic", mock_mode=True)
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="Tectonic 0.15.0\n")
        assert compiler.check_tectonic_available() is True

    # When tectonic binary exits with non-zero code or fails
    with patch("subprocess.run") as mock_run:
        mock_run.side_effect = FileNotFoundError("Executable not found")
        assert compiler.check_tectonic_available() is False


def test_generate_mcm_template():
    """Test MCM competition paper LaTeX template generation with all mandatory sections."""
    compiler = TectonicCompiler()

    paper_md = """# Optimal Drone Dispatch Strategy
## Abstract
This paper proposes an integer programming model for drone delivery optimization.

## Problem Restatement
The problem requires routing a fleet of delivery drones under battery constraints.

## Model Assumptions
1. Weather conditions remain uniform.
2. Battery depletion is linear with payload weight.

## Model Construction
We formulate the mixed-integer linear programming model:
$$
\\min \\sum_{i} \\sum_{j} c_{ij} x_{ij}
$$

| Drone Type | Capacity | Range |
|---|---|---|
| Alpha | 5kg | 20km |
| Beta | 10kg | 15km |

## Results and Analysis
The simulation achieves a 28% reduction in total delivery time.
- Fleet utilization: 92%
- Average battery margin: 15%

## Sensitivity Analysis
We perturbed wind resistance by ±20% and observed robust stability.

## Strengths and Weaknesses
Strengths include computational efficiency and high scalability.

## References
1. Smith et al., Journal of Routing, 2025.
"""

    latex_code = compiler.generate_mcm_template(paper_md, title="Optimal Drone Dispatch Strategy")

    # Documentclass verification
    assert r"\documentclass[12pt]{article}" in latex_code
    assert r"\title{Optimal Drone Dispatch Strategy}" in latex_code
    assert r"\author{Team \# 2600000}" in latex_code

    # Key MCM Section Markers
    assert r"\begin{abstract}" in latex_code
    assert r"\section{Problem Restatement}" in latex_code
    assert r"\section{Model Assumptions and Notations}" in latex_code
    assert r"\section{Model Construction}" in latex_code
    assert r"\section{Results and Analysis}" in latex_code
    assert r"\section{Sensitivity Analysis}" in latex_code
    assert r"\section{Strengths and Weaknesses}" in latex_code
    assert r"\section{References}" in latex_code

    # Mathematical environments & tables
    assert r"\begin{equation}" in latex_code
    assert r"\begin{table}" in latex_code
    assert r"\toprule" in latex_code
    assert r"\midrule" in latex_code
    assert r"\bottomrule" in latex_code
    assert r"\begin{itemize}" in latex_code or r"\begin{enumerate}" in latex_code

    # Scaffold verification when paper_md is minimal
    scaffold = compiler.generate_mcm_template("Minimal paper text")
    assert r"\documentclass[12pt]{article}" in scaffold
    assert r"\section{Problem Restatement}" in scaffold
    assert r"\section{Model Construction}" in scaffold
    assert r"\section{Results and Analysis}" in scaffold
    assert r"\section{Sensitivity Analysis}" in scaffold
    assert r"\section{Strengths and Weaknesses}" in scaffold


def test_generate_iclr_template():
    """Test ICLR academic conference LaTeX template generation with all mandatory sections."""
    compiler = TectonicCompiler()

    paper_md = """# Representation Learning via Geometric Manifolds
## Abstract
We present a geometric framework for self-supervised representation learning.

## Introduction
Representation learning has witnessed profound breakthroughs across domains.

## Related Work
Previous contrastive approaches rely on data augmentation.

## Method
We define our manifold embedding operator as follows:
$$
\\mathcal{L}_{\\text{geom}} = \\| f(x) - f(x') \\|^2
$$

## Experiments
We evaluate our model across ImageNet-1K and CIFAR-100 benchmarks.

## Conclusion
Our work establishes geometric guarantees for latent representations.

## References
1. Vaswani et al., Attention is All You Need, NeurIPS 2017.
"""

    latex_code = compiler.generate_iclr_template(paper_md, title="Geometric Representation Learning")

    # Documentclass verification
    assert r"\documentclass{article}" in latex_code
    assert r"\title{Geometric Representation Learning}" in latex_code
    assert "Anonymous Authors" in latex_code
    assert "ICLR" in latex_code

    # Key ICLR Section Markers
    assert r"\begin{abstract}" in latex_code
    assert r"\section{Introduction}" in latex_code
    assert r"\section{Related Work}" in latex_code
    assert r"\section{Method}" in latex_code
    assert r"\section{Experiments}" in latex_code
    assert r"\section{Conclusion}" in latex_code
    assert r"\section{References}" in latex_code

    # Scaffold verification when paper_md is minimal
    scaffold = compiler.generate_iclr_template("Empty content")
    assert r"\documentclass{article}" in scaffold
    assert r"\section{Introduction}" in scaffold
    assert r"\section{Related Work}" in scaffold
    assert r"\section{Method}" in scaffold
    assert r"\section{Experiments}" in scaffold
    assert r"\section{Conclusion}" in scaffold


def test_clean_latex_errors():
    """Test automated repair of common LaTeX errors."""
    compiler = TectonicCompiler()

    # 1. Unclosed equation environment
    raw_tex_1 = r"""\documentclass{article}
\begin{document}
Here is an unclosed formula:
\begin{equation}
E = mc^2
\end{document}
"""
    cleaned_1 = compiler.clean_latex_errors(raw_tex_1)
    assert r"\end{equation}" in cleaned_1
    assert r"\end{document}" in cleaned_1

    # 2. Unclosed itemize and document
    raw_tex_2 = r"""\documentclass{article}
\begin{document}
\begin{itemize}
\item First point
\item Second point
"""
    cleaned_2 = compiler.clean_latex_errors(raw_tex_2)
    assert r"\end{itemize}" in cleaned_2
    assert r"\end{document}" in cleaned_2

    # 3. Markdown code fence wrapping
    raw_tex_3 = """```latex
\\documentclass{article}
\\begin{document}
Hello World!
\\end{document}
```"""
    cleaned_3 = compiler.clean_latex_errors(raw_tex_3)
    assert "```" not in cleaned_3
    assert r"\documentclass{article}" in cleaned_3

    # 4. Unescaped percent signs in statistics
    raw_tex_4 = r"""\documentclass{article}
\begin{document}
We achieve 95% accuracy and 12.5% reduction in latency.
$x = 5\%$ is unchanged inside math.
\end{document}
"""
    cleaned_4 = compiler.clean_latex_errors(raw_tex_4)
    assert r"95\%" in cleaned_4
    assert r"12.5\%" in cleaned_4
    assert "$x = 5\\%$" in cleaned_4

    # 5. Unescaped underscores in text
    raw_tex_5 = r"""\documentclass{article}
\begin{document}
The learning_rate parameter was tuned with model_v2.
Inline math $x_1 + x_2$ should remain untouched.
\end{document}
"""
    cleaned_5 = compiler.clean_latex_errors(raw_tex_5)
    assert r"learning\_rate" in cleaned_5
    assert r"model\_v2" in cleaned_5
    assert "$x_1 + x_2$" in cleaned_5

    # 6. Unescaped ampersand in text (not in tabular)
    raw_tex_6 = r"""\documentclass{article}
\begin{document}
Collaboration between R&D and AT&T lab.
\begin{tabular}{cc}
A & B \\
\end{tabular}
\end{document}
"""
    cleaned_6 = compiler.clean_latex_errors(raw_tex_6)
    assert r"R\&D" in cleaned_6
    assert r"AT\&T" in cleaned_6
    assert "A & B" in cleaned_6

    # 7. Markdown bold and italic conversion
    raw_tex_7 = r"""\documentclass{article}
\begin{document}
This is **crucial** and *novel* result.
\end{document}
"""
    cleaned_7 = compiler.clean_latex_errors(raw_tex_7)
    assert r"\textbf{crucial}" in cleaned_7
    assert r"\textit{novel}" in cleaned_7

    # 8. Unicode smart quotes and dashes
    raw_tex_8 = r"""\documentclass{article}
\begin{document}
“Quoted phrase” and ‘single’ — dash.
\end{document}
"""
    cleaned_8 = compiler.clean_latex_errors(raw_tex_8)
    assert '"Quoted phrase"' in cleaned_8
    assert "'single'" in cleaned_8
    assert "--- dash." in cleaned_8

    # 9. Space in \begin {env} -> \begin{env}
    raw_tex_9 = r"""\documentclass{article}
\begin {document}
\begin {equation}
y = x
\end {equation}
\end {document}
"""
    cleaned_9 = compiler.clean_latex_errors(raw_tex_9)
    assert r"\begin{document}" in cleaned_9
    assert r"\begin{equation}" in cleaned_9
    assert r"\end{equation}" in cleaned_9
    assert r"\end{document}" in cleaned_9


def test_compile_paper_mock_mode(tmp_path):
    """Test successful compilation under graceful mock mode."""
    compiler = TectonicCompiler(work_dir=tmp_path, mock_mode=True)

    paper_md = """# Mathematical Evaluation of Traffic Flow
## Abstract
We model vehicular density across urban intersections.

## Problem Restatement
Urban congestion peaks during rush hours.

## Model Construction
$$
q = k \\cdot v
$$

## Results and Analysis
Congestion is mitigated by 32%.
"""

    out_dir = tmp_path / "mock_build"
    result = compiler.compile_paper(paper_md, output_dir=out_dir, template="mcm")

    assert result.status == CompileStatus.SUCCESS
    assert result.pdf_path is not None
    assert result.pdf_path.is_file()
    assert result.pdf_path.name == "paper.pdf"
    assert result.duration_seconds >= 0.0
    assert result.word_count > 0
    assert result.error_message is None
    assert "[Mock Mode]" in result.log_output

    # Validate that generated PDF is syntactically conforming
    pdf_bytes = result.pdf_path.read_bytes()
    assert pdf_bytes.startswith(b"%PDF-1.4")
    assert b"%%EOF" in pdf_bytes

    # Parse with PyMuPDF (fitz)
    import fitz
    doc = fitz.open(str(result.pdf_path))
    assert doc.page_count >= 1
    doc.close()


def test_compile_paper_iclr_mock_mode(tmp_path):
    """Test compilation with ICLR template in mock mode."""
    compiler = TectonicCompiler(work_dir=tmp_path, mock_mode=True)

    paper_md = """# Self-Supervised Vision Transformers
## Abstract
We present an attention-driven representation approach.
## Introduction
Visual representations benefit from global context.
## Method
Attention formulations.
## Experiments
Top-1 accuracy improves to 84.5%.
## Conclusion
Conclusions and insights.
"""

    result = compiler.compile_paper(paper_md, output_dir=tmp_path, template="iclr")

    assert result.status == CompileStatus.SUCCESS
    assert result.pdf_path is not None
    assert result.pdf_path.exists()
    assert result.word_count > 0


def test_compile_paper_timeout(tmp_path):
    """Test timeout handling and process termination."""
    compiler = TectonicCompiler(tectonic_path="tectonic", timeout=0.1, work_dir=tmp_path, mock_mode=False)

    tex_content = r"""\documentclass{article}
\begin{document}
Hello Timeout
\end{document}
"""

    # Mock check_tectonic_available to return True
    with patch.object(compiler, "check_tectonic_available", return_value=True):
        # Mock subprocess.Popen to trigger TimeoutExpired
        with patch("subprocess.Popen") as mock_popen_cls:
            mock_proc = MagicMock()
            mock_proc.pid = 12345
            mock_proc.communicate.side_effect = subprocess.TimeoutExpired(cmd=["tectonic"], timeout=0.1)
            mock_popen_cls.return_value = mock_proc

            with patch("os.killpg") as mock_killpg, patch("os.getpgid", return_value=12345):
                result = compiler.compile_paper(tex_content, output_dir=tmp_path)

                assert result.status == CompileStatus.TIMEOUT
                assert result.pdf_path is None
                assert "timed out after" in (result.error_message or "")
                mock_killpg.assert_called_once()


def test_tectonic_not_found_when_mock_disabled(tmp_path):
    """Test explicit error status when tectonic is absent and mock mode is disabled."""
    compiler = TectonicCompiler(tectonic_path="/invalid/tectonic", timeout=10.0, work_dir=tmp_path, mock_mode=False)

    with patch.object(compiler, "check_tectonic_available", return_value=False):
        result = compiler.compile_paper(r"\documentclass{article}\begin{document}Hi\end{document}", output_dir=tmp_path)

        assert result.status == CompileStatus.TECTONIC_NOT_FOUND
        assert result.pdf_path is None
        assert "not found and mock mode is disabled" in (result.error_message or "")


def test_real_tectonic_execution_success(tmp_path):
    """Test real compilation path when tectonic returns 0 and PDF is created."""
    compiler = TectonicCompiler(tectonic_path="tectonic", timeout=60.0, work_dir=tmp_path, mock_mode=False)

    pdf_file = tmp_path / "paper.pdf"
    pdf_file.write_bytes(_generate_minimal_valid_pdf("Real Tectonic", "Sample content"))

    with patch.object(compiler, "check_tectonic_available", return_value=True):
        with patch("subprocess.Popen") as mock_popen:
            mock_proc = MagicMock()
            mock_proc.returncode = 0
            mock_proc.communicate.return_value = ("Tectonic compilation finished.", "")
            mock_popen.return_value = mock_proc

            result = compiler.compile_paper(r"\documentclass{article}\begin{document}Success\end{document}", output_dir=tmp_path)

            assert result.status == CompileStatus.SUCCESS
            assert result.pdf_path == pdf_file
            assert "Tectonic compilation finished" in result.log_output
            assert result.word_count > 0


def test_real_tectonic_execution_failure(tmp_path):
    """Test real compilation path when tectonic fails with compiler error."""
    compiler = TectonicCompiler(tectonic_path="tectonic", timeout=60.0, work_dir=tmp_path, mock_mode=False)

    with patch.object(compiler, "check_tectonic_available", return_value=True):
        with patch("subprocess.Popen") as mock_popen:
            mock_proc = MagicMock()
            mock_proc.returncode = 1
            mock_proc.communicate.return_value = ("", "Fatal error occurred, no output PDF file produced!")
            mock_popen.return_value = mock_proc

            result = compiler.compile_paper(r"\documentclass{article}\begin{document}Broken\end{document}", output_dir=tmp_path)

            assert result.status == CompileStatus.FAILED
            assert result.pdf_path is None
            assert "Fatal error occurred" in (result.error_message or "")


def test_word_count_estimation():
    """Test bilingual and LaTeX stripped word count estimation."""
    compiler = TectonicCompiler()

    # English text
    tex_en = r"""\documentclass{article}
\begin{document}
We propose a mathematical model to optimize bike repositioning across five zones.
\end{document}
"""
    words_en = compiler._estimate_word_count(tex_en)
    assert 8 <= words_en <= 20

    # Chinese text
    tex_zh = r"""\documentclass{article}
\begin{document}
本文提出了基于混合整数线性规划的无人机调度算法模型。
\end{document}
"""
    words_zh = compiler._estimate_word_count(tex_zh)
    assert words_zh >= 15


def test_custom_output_dir_and_file_generation(tmp_path):
    """Test custom output directory and created file paths."""
    compiler = TectonicCompiler(work_dir=tmp_path / "default_dir", mock_mode=True)
    custom_dir = tmp_path / "special_output"

    tex_content = r"""\documentclass{article}
\begin{document}
Custom directory test.
\end{document}
"""
    result = compiler.compile_paper(tex_content, output_dir=custom_dir)

    assert result.status == CompileStatus.SUCCESS
    assert (custom_dir / "paper.tex").is_file()
    assert (custom_dir / "paper.pdf").is_file()
    assert result.pdf_path == custom_dir / "paper.pdf"


def test_compile_result_pydantic_serialization(tmp_path):
    """Test CompileResult model serialization and field access."""
    pdf_file = tmp_path / "test.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n%%EOF")

    res = CompileResult(
        status=CompileStatus.SUCCESS,
        pdf_path=pdf_file,
        log_output="Build passed",
        error_message=None,
        duration_seconds=1.23,
        word_count=500,
    )

    data = res.model_dump()
    assert data["status"] == "success"
    assert data["pdf_path"] == pdf_file
    assert data["duration_seconds"] == 1.23
    assert data["word_count"] == 500

    # Test JSON serialization
    json_str = res.model_dump_json()
    assert '"status":"success"' in json_str
    assert '"word_count":500' in json_str


def test_nested_unclosed_environments():
    """Test deeply nested unclosed LaTeX environments."""
    compiler = TectonicCompiler()

    raw = r"""\documentclass{article}
\begin{document}
\begin{table}[h]
\begin{tabular}{cc}
1 & 2 \\
\end{document}
"""
    cleaned = compiler.clean_latex_errors(raw)
    assert r"\end{tabular}" in cleaned
    assert r"\end{table}" in cleaned
    assert r"\end{document}" in cleaned
    # Check ordering: tabular should close before table, and table before document
    tab_idx = cleaned.rfind(r"\end{tabular}")
    table_idx = cleaned.rfind(r"\end{table}")
    doc_idx = cleaned.rfind(r"\end{document}")
    assert tab_idx < table_idx < doc_idx


def test_chinese_latex_paper_mock_compilation(tmp_path):
    """Test full Chinese mathematical modeling paper mock compilation."""
    compiler = TectonicCompiler(work_dir=tmp_path, mock_mode=True)

    chinese_paper = """# 城市共享单车调度优化模型
## 摘要
针对早晚高峰潮汐现象，本文提出了两阶段启发式重分配算法。

## 问题重述
某市核心商务区单车早高峰严重淤积，需求预测误差达35%。

## 模型假设
1. 需求服从非齐次泊松过程。
2. 调度车辆装载容量为30辆。

## 模型建立
目标函数最小化总调度成本与未满足需求惩罚：
$$
\\min \\sum_{t} (c_{\\text{trans}} d_t + c_{\\text{loss}} p_t)
$$

## 结果分析
系统仿真表明调度效率提升了 40%，未满足率降低至 5.2%。

## 敏感性分析
在需求波动 ±30% 范围内，解的偏离度小于 4%。

## 优缺点评价
优点是求解迅速，缺点是未考虑极端天气突发影响。

## 参考文献
1. 张三, 李四. 共享交通系统优化. 运筹学学报, 2026.
"""
    result = compiler.compile_paper(chinese_paper, template="mcm")
    assert result.status == CompileStatus.SUCCESS
    assert result.pdf_path is not None
    assert result.pdf_path.is_file()
    assert result.word_count > 50

