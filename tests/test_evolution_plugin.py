"""Tests for labagent_evolution plugin."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin import Context


def test_evolution_persists_review_lessons(tmp_path):
    from labagent.plugin.context import Context
    from labagent_evolution.plugin import EvolutionPlugin
    captured = []
    ctx = Context()
    p = EvolutionPlugin(memory_path=tmp_path / "memory.jsonl", max_entries=10)
    p.setup(ctx)
    ctx.on("evolution/lessons", lambda r: captured.append(r))
    ctx.emit("session/end", {
        "run_id": "r1",
        "review": {
            "scores": {"novelty": 2, "soundness": 1},
            "major_issues": ["实验规模太小", "缺基线对比"],
            "summary": "整体薄弱",
        },
    })
    assert len(captured) == 1
    ev = captured[0]
    assert "实验规模太小" in ev["lessons_text"]
    assert "缺基线对比" in ev["lessons_text"]
    # File written
    assert (tmp_path / "memory.jsonl").exists()


def test_evolution_loads_recent_lessons(tmp_path):
    from labagent.plugin.context import Context
    from labagent_evolution.plugin import EvolutionPlugin
    memory = tmp_path / "memory.jsonl"
    # Pre-populate memory
    memory.write_text(json.dumps({
        "run_id": "r0",
        "ts": 1000.0,
        "scores": {"novelty": 2},
        "lessons": ["跑题之前没有 baseline 对比", "代码 truncated 没 main()"],
    }) + "\n")
    p = EvolutionPlugin(memory_path=memory, max_entries=10)
    p.setup(Context())
    lessons = p.load_recent_lessons(n=5)
    assert len(lessons) == 1
    # Each entry has 'lessons' (list) and 'run_id'
    assert lessons[0]["run_id"] == "r0"
    assert any("baseline" in l for l in lessons[0]["lessons"])


def test_evolution_caps_memory_size(tmp_path):
    from labagent.plugin.context import Context
    from labagent_evolution.plugin import EvolutionPlugin
    memory = tmp_path / "memory.jsonl"
    p = EvolutionPlugin(memory_path=memory, max_entries=3)
    p.setup(Context())
    for i in range(5):
        ctx = Context()
        p2 = EvolutionPlugin(memory_path=memory, max_entries=3)
        p2.setup(ctx)
        p2._on_session_end({
            "run_id": f"r{i}",
            "review": {
                "scores": {"novelty": 3},
                "major_issues": [f"issue {i}"],
                "summary": "x",
            },
        })
    lines = memory.read_text().strip().split("\n")
    # Only the most recent max_entries=3 should remain
    assert len(lines) == 3
    entries = [json.loads(l) for l in lines]
    run_ids = {e["run_id"] for e in entries}
    # The 3 most recent should be r2, r3, r4
    assert "r4" in run_ids


def test_evolution_format_lessons_for_prompt():
    from labagent_evolution.plugin import EvolutionPlugin
    entries = [
        {"run_id": "r1", "scores": {"novelty": 2}, "lessons": ["code truncated"]},
        {"run_id": "r2", "scores": {"novelty": 1}, "lessons": ["no baseline"]},
    ]
    text = EvolutionPlugin._format_lessons_for_prompt(entries)
    assert "r2" in text
    assert "r1" in text
    assert "code truncated" in text
    assert "no baseline" in text
