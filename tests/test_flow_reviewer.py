"""Tests for the flow & readability reviewer and venue skeletons."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT / "scripts"), str(ROOT / "src")):
    if p not in sys.path:
        sys.path.insert(0, p)

from labagent_flow_reviewer import FlowReviewerPlugin
from labagent_flow_reviewer.plugin import _first_json, _normalize_flow_payload
from labagent_pipeline.paper_templates import get_skeleton, skeleton_briefs


# ---- JSON extraction ----

def test_first_json_plain():
    assert _first_json('{"flow_score": 4}') == {"flow_score": 4}


def test_first_json_with_prose():
    text = 'Here is my review:\n```json\n{"flow_score": 3, "issues": []}\n```'
    assert _first_json(text) == {"flow_score": 3, "issues": []}


def test_first_json_none():
    assert _first_json("no json here") is None


# ---- Normalisation ----

def test_normalize_clamps_score():
    p = _normalize_flow_payload({"flow_score": 9}, "zh")
    assert p["flow_score"] == 5
    p = _normalize_flow_payload({"flow_score": "bad"}, "zh")
    assert p["flow_score"] == 3


def test_normalize_filters_unknown_types():
    raw = {"flow_score": 4, "issues": [
        {"type": "卡壳", "location": "引言", "quote": "...", "fix": "..."},
        {"type": "nonsense", "location": "x", "quote": "y", "fix": "z"},
    ]}
    p = _normalize_flow_payload(raw, "zh")
    assert len(p["issues"]) == 1
    assert p["issues"][0]["type"] == "卡壳"


def test_normalize_en_types():
    raw = {"flow_score": 3, "issues": [{"type": "run_on", "quote": "long"}]}
    p = _normalize_flow_payload(raw, "en")
    assert p["issues"][0]["type"] == "run_on"


def test_normalize_empty_payload():
    p = _normalize_flow_payload({}, "zh")
    assert p["flow_score"] == 3 and p["issues"] == []


# ---- Plugin with mock LLM ----

def _mock_llm_response(payload: dict):
    def llm(system, user, max_tokens=1000):
        return {"choices": [{"message": {"content": json.dumps(payload,
                                                            ensure_ascii=False)}}]}
    return llm


def test_review_flow_zh(tmp_path):
    llm = _mock_llm_response({
        "flow_score": 4,
        "issues": [
            {"type": "生造词", "location": "3. 方法", "quote": "时空自回归建摸",
             "fix": "改为'时空自回归建模'"},
            {"type": "长难句", "location": "摘要", "quote": "一句60+字…",
             "fix": "拆成两句"},
        ],
        "summary": "总体流畅",
    })
    fr = FlowReviewerPlugin(llm_call=llm, out_dir=tmp_path)
    p = fr.review_flow("# 论文\n正文", run_id="t1", output_language="zh")
    assert p["flow_score"] == 4
    assert len(p["issues"]) == 2
    assert p["run_id"] == "t1"
    assert (tmp_path / "t1-flow.json").exists() is False  # review_flow does not write


def test_review_flow_en_skeleton_injected(tmp_path):
    captured = {}

    def llm(system, user, max_tokens=1000):
        captured["system"] = system
        return {"choices": [{"message": {"content": json.dumps({"flow_score": 5,
                                                                "issues": []})}}]}

    fr = FlowReviewerPlugin(llm_call=llm, out_dir=tmp_path)
    p = fr.review_flow("paper", run_id="t2", output_language="en",
                       skeleton_briefs="1. Introduction — motivation")
    assert p["issues"] == []
    assert "Introduction" in captured["system"]


def test_review_flow_llm_failure(tmp_path):
    def llm(system, user, max_tokens=1000):
        raise RuntimeError("backend down")

    fr = FlowReviewerPlugin(llm_call=llm, out_dir=tmp_path)
    p = fr.review_flow("paper", run_id="t3")
    assert p["flow_score"] == 3 and p["issues"] == []


# ---- Venue skeletons ----

def test_skeleton_generic_cn():
    sk = get_skeleton("generic-cn")
    assert sk[0]["key"] == "intro"
    assert "结果" in sk[4]["title"]


def test_skeleton_acl_has_limitations():
    sk = get_skeleton("acl")
    assert any(s["key"] == "limitations" for s in sk)


def test_skeleton_unknown_falls_back():
    sk = get_skeleton("nonexistent")
    assert sk[0]["key"] == "intro"


def test_skeleton_briefs_text():
    text = skeleton_briefs("iclr2026")
    assert "Introduction" in text and "Reproducibility" not in text[:20]
