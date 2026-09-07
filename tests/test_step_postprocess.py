"""Tests for scripts/step_postprocess.py."""
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from step_postprocess import (
    process_code,
    process_modeling,
    process_writing,
    process_research,
    process_review,
    process_compile,
    process_step,
)


class TestProcessCode:
    def test_extracts_first_code_block(self):
        raw = (
            "The user wants me to write Python code for VRP. "
            "Let me think about the structure first.\n\n"
            "```python\nimport numpy as np\ndef solve():\n    return 42\n```\n\n"
            "This should work. The code above does X."
        )
        out = process_code(raw)
        assert out["format"] == "code_block"
        assert "import numpy" in out["code"]
        assert "def solve" in out["code"]
        assert "return 42" in out["code"]
        # The thinking text should not be in the code
        assert "Let me think" not in out["code"]

    def test_no_code_block_returns_raw(self):
        raw = "Sorry, I cannot write code right now."
        out = process_code(raw)
        assert out["format"] == "raw"
        assert "Sorry" in out["code"]

    def test_multiple_blocks_returns_first(self):
        raw = (
            "```python\nprint(1)\n```\n"
            "Now the second:\n"
            "```python\nprint(2)\n```"
        )
        out = process_code(raw)
        assert "print(1)" in out["code"]
        assert "print(2)" not in out["code"]


class TestProcessModeling:
    def test_extracts_json(self):
        raw = (
            "Let me design the model.\n\n"
            '{"sub_problems": [{"id": "sp1", "description": "x", "model_type": "MIP", "formulation": "y"}], '
            '"assumptions": ["a1"], "notation": {"x": "var"}}\n\n'
            "That should be enough."
        )
        out = process_modeling(raw)
        assert out["format"] == "json"
        assert out["data"]["sub_problems"][0]["id"] == "sp1"

    def test_no_json_returns_raw(self):
        raw = "I couldn't figure out a good model."
        out = process_modeling(raw)
        assert out["format"] == "raw"
        assert out["data"] is None


class TestProcessWriting:
    def test_extracts_chinese_sections(self):
        raw = (
            "The user wants a Chinese abstract. Let me draft it.\n\n"
            "Counting characters: 1 2 3...\n\n"
            "【研究问题】共享单车调度问题\n"
            "【方法】提出算法\n"
            "【主要结果】降低 10%\n"
            "【意义】重要\n\n"
            "Keywords: VRP, RL, scheduling"
        )
        out = process_writing(raw)
        assert out["format"] == "structured"
        assert "【研究问题】" in out["abstract"]
        assert "Keywords" not in out["abstract"]  # keyword line stripped
        # Keywords extracted
        kws = out["keywords"]
        assert "VRP" in kws and "RL" in kws and "scheduling" in kws

    def test_no_chinese_markers(self):
        raw = "Just a plain summary with no structured markers."
        out = process_writing(raw)
        # Should still return something usable
        assert "abstract" in out
        assert out["format"] == "structured"


class TestProcessResearch:
    def test_strips_thinking(self):
        raw = (
            "The user wants a literature review. Let me think about key papers.\n\n"
            "Real research content starts here with paper summaries."
        )
        out = process_research(raw)
        assert "Let me think" not in out["text"]
        assert "Real research content" in out["text"]


class TestProcessReview:
    def test_extracts_scores(self):
        raw = (
            "Here's my review:\n"
            "- novelty: 4/5\n"
            "- soundness: 3/5\n"
            "- clarity: 5/5\n"
            "- significance: 4/5\n"
            "Overall recommendation: revise"
        )
        out = process_review(raw)
        assert out["scores"]["novelty"] == 4.0
        assert out["scores"]["soundness"] == 3.0
        assert out["scores"]["clarity"] == 5.0
        assert out["recommendation"] == "revise"

    def test_missing_scores(self):
        raw = "Looks good overall."
        out = process_review(raw)
        assert out["scores"] == {}
        assert out["recommendation"] is None


class TestProcessCompile:
    def test_strips_thinking(self):
        raw = "Let me draft a one-line summary.\n\n本研究提出新算法,降低 10% 调度成本。"
        out = process_compile(raw)
        assert "Let me" not in out["text"]
        assert "本研究" in out["text"]


class TestProcessStep:
    def test_dispatch(self):
        out = process_step("code", "```python\nprint(1)\n```")
        assert out["format"] == "code_block"
        out = process_step("writing", "【研究问题】x")
        assert out["format"] == "structured"
        out = process_step("unknown_step", "x")
        assert out["format"] == "raw"


class TestMidResponseThinking:
    """Tests for stripping thinking in the middle of LLM output."""

    def test_strips_mid_response_key_challenges(self):
        from step_postprocess import process_writing
        raw = """研究问题: VRP for bikes.

Key challenges addressed:
- Scalability
- Pareto trade-offs

研究方法: 本文提出新方法,优化 25%。"""
        out = process_writing(raw)
        assert "Key challenges" not in out["abstract"]
        assert "研究方法" in out["abstract"]

    def test_strips_about_n_characters_meta(self):
        from step_postprocess import process_writing
        raw = "About 200 characters. Let me count: 1 2 3.\n\n【研究问题】VRP\n【方法】新算法\n【主要结果】降低 12% 成本\n【意义】重要。\n\nKeywords: VRP, scheduling"
        out = process_writing(raw)
        assert "About 200" not in out["abstract"]
        assert "研究问题" in out["abstract"]

    def test_strips_main_results_implied(self):
        from step_postprocess import process_writing
        raw = """Main results from the code step (implied):
- The code implements the full workflow
- Likely demonstrates the effectiveness

研究方法: 本文提出新方法。"""
        out = process_writing(raw)
        assert "Main results" not in out["abstract"]
        assert "Likely demonstrates" not in out["abstract"]
        assert "研究方法" in out["abstract"]

    def test_strips_let_me_count_meta(self):
        from step_postprocess import process_writing
        raw = """Let me try 200 characters counting. (counting)
(1)...(50)...(200)

【研究问题】测试
【方法】方法
【主要结果】结果
【意义】意义。

Keywords: A, B"""
        out = process_writing(raw)
        assert "Let me" not in out["abstract"]
        assert "【研究问题】" in out["abstract"]
