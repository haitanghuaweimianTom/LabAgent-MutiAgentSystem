"""End-to-end tests for the publication pipeline (no network / live LLM required)."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

GOOD_CODE = """```python
import random
random.seed(0)
baseline = [10.0 + random.random() for _ in range(5)]
proposed = [8.0 + random.random() for _ in range(5)]
print("baseline")
print(f"total_cost: {sum(baseline):.4f}")
print("proposed")
print(f"total_cost: {sum(proposed):.4f}")
```"""

BAD_CODE = """```python
raise RuntimeError("deliberate failure for self-heal test")
```"""


def _resp(content: str, tokens: int = 100) -> dict:
    return {
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        "usage": {"total_tokens": tokens},
    }


class FakeLLM:
    """Deterministic LLM that triggers self-heal, ablation and self-refine."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.code_calls = 0
        self.review_calls = 0
        self.refine_code_calls = 0
        self.refine_writing_calls = 0

    def __call__(self, system: str, user: str, max_tokens: int = 16000) -> dict:
        self.calls.append((system, user))
        s, u = system, user
        if "上一版 Python 代码执行失败" in u:
            return _resp(GOOD_CODE)
        if "你是 Python 工程师" in s and "给定一段原始代码" in s:
            return _resp(GOOD_CODE)
        if "你是 Python 工程师" in s:
            self.code_calls += 1
            return _resp(BAD_CODE if self.code_calls == 1 else GOOD_CODE)
        if "3 个不同" in s:
            return _resp(json.dumps([
                {"id": "D1", "title": "Hybrid RL", "approach": "hybrid",
                 "novelty": 4, "feasibility": 4, "impact": 4},
                {"id": "D2", "title": "Greedy baseline", "approach": "heuristic",
                 "novelty": 2, "feasibility": 5, "impact": 2},
            ]))
        if "严谨的科研助手" in s:
            return _resp("(1) 论文分析: 现有方法依赖静态规则。\n(2) 研究缺口: 缺少自适应协同。\n"
                         "(3) 新颖方向: 数据驱动的多目标调度。\n(4) 预期贡献: 降低调度成本。")
        if "潜在" in s or "薄弱点" in s:
            return _resp("1. 样本规模有限。\n2. 需要更强基线。\n3. 缺统计显著性。")
        if "component ablation" in s.lower():
            return _resp(json.dumps([
                {"name": "no_adaptive", "modification": "Use static scheduling",
                 "expected_impact": "show adaptive component value"},
            ]))
        if "数学建模专家" in s:
            return _resp(json.dumps({"sub_problems": [
                {"id": "sp1", "description": "Minimize total cost", "model_type": "MIP",
                 "formulation": "min \\sum c_ij x_ij"},
            ], "assumptions": ["Demand is known"], "notation": {"c_ij": "unit cost"}}))
        if "摘要" in s or "writing" in s.lower():
            self.refine_writing_calls += 1
            return _resp("【研究问题】调度优化\n【方法】自适应多目标优化\n"
                         "【主要结果】见实验结果节\n【意义】提升运营效率。\n\nKeywords: VRP, RL")
        if "Results & Discussion" in u:
            return _resp("实验结果显示 proposed 相比 baseline 降低总调度成本,"
                         "所有数据均来自真实子进程输出。")
        if "ICLR" in s or "审阅" in s:
            self.review_calls += 1
            if self.review_calls == 1:
                return _resp(json.dumps({
                    "scores": {"novelty": 2, "soundness": 2, "clarity": 2, "significance": 2},
                    "recommendation": "reject",
                    "major_issues": ["缺少真实实验", "讨论不足"],
                    "minor_issues": ["格式待改进"],
                    "summary": "needs revision",
                }))
            return _resp(json.dumps({
                "scores": {"novelty": 4, "soundness": 4, "clarity": 4, "significance": 4},
                "recommendation": "accept",
                "major_issues": [], "minor_issues": [], "summary": "solid",
            }))
        if "请按 4 维度评审" in s:
            return _resp("创新性一般; 严谨性不足; 建议补充实验与统计显著性。")
        if "整理" in s or "compile" in s.lower():
            return _resp("提出自适应多目标调度框架,并由真实实验验证其有效性。")
        if "审稿人批评" in s:
            if "Python 工程师" in s:
                self.refine_code_calls += 1
                return _resp(GOOD_CODE)
            return _resp("【研究问题】调度优化\n【方法】改进后的自适应优化\n"
                         "【主要结果】见实验结果节\n【意义】提升运营效率。")
        return _resp("研究背景: 现有方法包括 A、B、C。")


def test_markdown_to_latex_renders_tables_and_code_without_duplication():
    from labagent_latex_writer.plugin import markdown_to_latex
    md = (
        "# Sample Paper\n\n"
        "## Results\n\n"
        "| Method | Cost |\n| --- | ---: |\n| baseline | 100 |\n| ours | 80 |\n\n"
        "```python\nprint('total_cost: 80')\n```\n\n"
        "Cost reduced by 20% with A_B and X^2.\n"
    )
    tex = markdown_to_latex(md, run_id="r")
    assert tex.count("\\title{") == 1
    assert tex.count("\\maketitle") == 1
    assert "\\begin{tabular}" in tex
    assert "\\begin{verbatim}" in tex
    assert "A\\_B" in tex
    assert "20\\%" in tex
    assert tex.count("Cost reduced by 20") == 1


def test_assemble_paper_uses_real_metrics_and_references():
    from labagent_data_analyzer import DataAnalyzerPlugin
    from labagent_pipeline import assemble_paper
    da = DataAnalyzerPlugin()
    da._on_experiment({
        "run_id": "r1", "returncode": 0,
        "stdout": "baseline\ntotal_cost: 100\nproposed\ntotal_cost: 80\n",
        "seed": 42, "is_seed": True,
    })
    da._on_experiment({
        "run_id": "r1", "returncode": 0,
        "stdout": "baseline\ntotal_cost: 101\nproposed\ntotal_cost: 79\n",
        "seed": 49, "is_seed": True,
    })
    da._on_experiment({
        "run_id": "r1-ab", "returncode": 0,
        "stdout": "baseline\ntotal_cost: 100\nproposed\ntotal_cost: 95\n",
        "ablation_name": "no_rl", "is_ablation": True,
    })
    md = assemble_paper(
        problem="Bike rebalancing optimization",
        results={"research": {"output": "Gap analysis text."},
                 "compile": {"output": "A validated framework."}},
        data_analyzer=da,
        literature=[{"title": "Real Paper", "authors": ["A. Author"],
                     "year": "2024", "url": "http://arxiv.org/abs/0000.00001"}],
        review={"major_issues": ["Needs more baselines"]},
        exp_events=[{"returncode": 0, "seed": 42}, {"returncode": 0, "seed": 49}],
    )
    assert "## 5. Results & Analysis" in md
    assert "### 5.3 Statistical Significance" in md
    assert "### 5.4 Ablation Study" in md
    assert "no_rl" in md
    assert "Real Paper" in md
    assert "Needs more baselines" in md
    assert "100" in md and "80" in md


@pytest.mark.asyncio
async def test_full_pipeline_closes_self_heal_seeds_ablation_refine_and_pdf(monkeypatch, tmp_path):
    import labagent_run as runner
    import labagent_paper_search.plugin as ps

    fake = FakeLLM()
    monkeypatch.setattr(runner, "_make_llm_call", lambda provider: fake)
    monkeypatch.setattr(runner, "_ROOT", tmp_path)
    monkeypatch.setattr(ps, "_search_arxiv", lambda query, max_results: [
        {"title": "Relevant Study", "authors": ["A. Smith"], "year": "2023",
         "abstract": "A real abstract.", "url": "http://arxiv.org/abs/1234.5678"}
    ])
    profile = tmp_path / "profiles" / "full.yaml"
    profile.parent.mkdir(parents=True, exist_ok=True)
    profile.write_text("name: full\nsteps: [research, debate, modeling, code, writing, review, compile]\n",
                       encoding="utf-8")
    rc = await runner._run_pipeline(
        profile, "Optimize bike rebalancing", "mock", run_id="e2e-run",
    )
    assert rc == 0
    out = tmp_path / "outputs" / "e2e-run"
    paper = (out / "paper.md").read_text(encoding="utf-8")
    report = json.loads((out / "runtime" / "run_report.json").read_text(encoding="utf-8"))
    pipe = report["pipeline"]
    assert pipe["code_retries"] >= 1
    assert pipe["multi_seed_runs"] == 3
    assert pipe["ablations"] >= 1
    assert pipe["review_rounds"] >= 2
    assert pipe["final_recommendation"] == "accept"
    assert pipe["latex_compiled"] is True
    assert (out / pipe["pdf_path"]).exists()
    assert "### 5.3 Statistical Significance" in paper
    assert "### 5.4 Ablation Study" in paper
    assert "Relevant Study" in paper
    assert "## 6. Discussion & Limitations" in paper
