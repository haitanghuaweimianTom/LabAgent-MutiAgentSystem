"""Tests for /goal slash command (labagent_goal)."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT / "scripts"), str(ROOT / "src")):
    if p not in sys.path:
        sys.path.insert(0, p)

import labagent_goal as g


def test_goal_prompt_block_empty():
    assert g.goal_prompt_block(None) == ""


def test_goal_prompt_block_full():
    goal = {
        "venue": "iclr2026", "template": "iclr2026",
        "metrics": ["RMSE", "PICP"],
        "sota": {"DeepAR": {"RMSE": 1.23}},
        "note": "重点写消融",
    }
    block = g.goal_prompt_block(goal)
    assert "iclr2026" in block
    assert "RMSE" in block and "PICP" in block
    assert "DeepAR" in block and "1.23" in block
    assert "重点写消融" in block
    assert "SOTA" in block


def test_set_and_load_roundtrip(monkeypatch, tmp_path):
    monkeypatch.setattr(g, "GOAL_PATH", tmp_path / "goal.json")
    args = type("A", (), {})()
    args.venue = "neurips2026"
    args.metrics = "RMSE, MAE"
    args.sota_file = ""
    args.sota_json = '{"GRU": {"RMSE": 0.8}}'
    args.note = ""
    rc = g.cmd_set(args)
    assert rc == 0
    goal = g.load_goal()
    assert goal["venue"] == "neurips2026"
    assert goal["template"] == "neurips2026"
    assert goal["metrics"] == ["RMSE", "MAE"]
    assert goal["sota"]["GRU"]["RMSE"] == 0.8


def test_venue_templates_cover_conferences():
    for v in ("iclr2026", "neurips2026", "acl", "generic-cn"):
        assert v in g.VENUE_TEMPLATES


def test_goal_file_corrupt_returns_none(monkeypatch, tmp_path):
    p = tmp_path / "goal.json"
    p.write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(g, "GOAL_PATH", p)
    assert g.load_goal() is None
