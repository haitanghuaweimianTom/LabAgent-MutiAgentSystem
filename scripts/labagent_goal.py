#!/usr/bin/env python3
"""LabAgent slash command: /goal — set the research goal for a paper run.

Usage:
    python scripts/labagent_goal.py set --venue iclr2026 \
        --metrics "RMSE,MAE,峰值RMSE" --sota-file sota.json [--note "..."]
    python scripts/labagent_goal.py show
    python scripts/labagent_goal.py clear

The goal is persisted to ``.labagent/goal.json`` and automatically injected
into every ``labagent_run.py`` paper pipeline: it drives topic selection
(research step), experiment design (modeling step: metric + SOTA alignment),
template selection (writing/LaTeX) and the review calibration.

--sota-file is a JSON file: {"baseline_name": {"metric": value, ...}, ...}
describing the published SOTA numbers the new method must be compared against.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
GOAL_PATH = _ROOT / ".labagent" / "goal.json"

# Venue name -> pipeline --template value (must exist in CONFERENCE_TEMPLATES).
VENUE_TEMPLATES = {
    "iclr2026": "iclr2026",
    "neurips2026": "neurips2026",
    "acl": "acl",
    "中文通用": "generic-cn",
    "generic-cn": "generic-cn",
}


def load_goal() -> dict | None:
    """Load the persisted goal, or None. Used by labagent_run.py."""
    try:
        data = json.loads(GOAL_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("venue") else None
    except Exception:
        return None


def goal_prompt_block(goal: dict | None) -> str:
    """Render the goal as a prompt-injection block ('' when no goal set)."""
    if not goal:
        return ""
    lines = ["【研究目标 (必须对齐)】"]
    lines.append(f"- 目标发表载体: {goal['venue']} (写作模板: {goal.get('template', 'generic-cn')})")
    metrics = goal.get("metrics") or []
    if metrics:
        lines.append(f"- 评价指标 (实验与论文必须覆盖): {', '.join(metrics)}")
    sota = goal.get("sota") or {}
    if sota:
        lines.append("- SOTA 基线目标 (已发表数字,供选题与实验设计对照):")
        for name, vals in list(sota.items())[:5]:
            if isinstance(vals, dict):
                fmt = ", ".join(f"{k}={v}" for k, v in list(vals.items())[:5])
                lines.append(f"  * {name}: {fmt}")
            else:
                lines.append(f"  * {name}: {vals}")
    if goal.get("note"):
        lines.append(f"- 补充要求: {goal['note']}")
    lines.append("- 选题方向必须服务于在该载体上发表:缺口分析要引用其常见评审关注点;"
                 "实验指标必须覆盖上述评价指标;方法贡献必须与 SOTA 基线可比。")
    return "\n".join(lines)


def cmd_set(args: argparse.Namespace) -> int:
    template = VENUE_TEMPLATES.get(args.venue, args.venue)
    sota: dict = {}
    if args.sota_file:
        try:
            sota = json.loads(Path(args.sota_file).read_text(encoding="utf-8"))
        except Exception as e:
            print(f"error: cannot read --sota-file: {e}", file=sys.stderr)
            return 2
    elif args.sota_json:
        try:
            sota = json.loads(args.sota_json)
        except Exception as e:
            print(f"error: --sota-json is not valid JSON: {e}", file=sys.stderr)
            return 2
    goal = {
        "venue": args.venue,
        "template": template,
        "metrics": [m.strip() for m in (args.metrics or "").split(",") if m.strip()],
        "sota": sota,
        "note": args.note or "",
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    GOAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    GOAL_PATH.write_text(json.dumps(goal, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    print(f"goal saved -> {GOAL_PATH}")
    print(goal_prompt_block(goal))
    return 0


def cmd_show(_: argparse.Namespace) -> int:
    goal = load_goal()
    if not goal:
        print("(no goal set) — run: /goal set --venue iclr2026 ...")
        return 0
    print(goal_prompt_block(goal))
    return 0


def cmd_clear(_: argparse.Namespace) -> int:
    if GOAL_PATH.exists():
        GOAL_PATH.unlink()
        print("goal cleared")
    else:
        print("(no goal to clear)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="/goal — research goal management")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_set = sub.add_parser("set", help="set the research goal")
    p_set.add_argument("--venue", required=True,
                       help=f"target venue; one of {sorted(VENUE_TEMPLATES)} "
                            "or a raw template name")
    p_set.add_argument("--metrics", default="",
                       help="comma-separated evaluation metrics")
    p_set.add_argument("--sota-file", default="",
                       help="JSON file with published SOTA numbers")
    p_set.add_argument("--sota-json", default="",
                       help="inline JSON with published SOTA numbers")
    p_set.add_argument("--note", default="", help="extra requirements")
    p_set.set_defaults(func=cmd_set)

    sub.add_parser("show", help="show the current goal").set_defaults(func=cmd_show)
    sub.add_parser("clear", help="clear the goal").set_defaults(func=cmd_clear)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
