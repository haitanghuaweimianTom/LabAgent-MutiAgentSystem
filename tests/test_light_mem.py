"""Tests for LightMem tripartite memory architecture."""

import time
from pathlib import Path

from src.memory.light_mem import (
    LightMem,
    LongTermMemory,
    MemoryEntry,
    MemoryTopic,
    SensoryMemory,
    TopicAwareSTM,
)


def test_sensory_memory_compression_and_classification():
    sensory = SensoryMemory()
    raw = (
        "The user wants me to do this.\n"
        "Here is the traceback for pulp solver:\n"
        "Traceback (most recent call last):\n"
        "  File solver.py line 42 in solve\n"
        "PulpSolverError: Infeasible or unbounded\n"
    )
    compressed = sensory.compress_text(raw, max_chars=100)
    assert "The user wants me to" not in compressed
    assert "Infeasible" in compressed or "traceback" in compressed

    # Topic classification
    t1 = sensory.classify_topic("PuLP solver returns optimal solution with zero residual")
    assert t1 == MemoryTopic.SOLVER_HEURISTIC

    t2 = sensory.classify_topic("Runtime traceback exception when loading dataset")
    assert t2 == MemoryTopic.ERROR_DIAGNOSTIC

    t3 = sensory.classify_topic("Decision variables bounds definition in Mathematical IR")
    assert t3 == MemoryTopic.MATH_FORMULATION

    t4 = sensory.classify_topic("Novel baseline paper on arxiv with github code repository")
    assert t4 == MemoryTopic.LITERATURE_INSIGHT


def test_topic_aware_stm_isolation():
    stm = TopicAwareSTM(capacity_per_topic=2)
    e1 = MemoryEntry(
        id="m1",
        topic=MemoryTopic.SOLVER_HEURISTIC,
        summary="Set CBC gap tolerance to 0.01",
        content="pulp.PULP_CBC_CMD(gapRel=0.01)",
    )
    e2 = MemoryEntry(
        id="m2",
        topic=MemoryTopic.SOLVER_HEURISTIC,
        summary="Use dual simplex for degenerate LP",
        content="dual simplex method avoids cycling",
    )
    e3 = MemoryEntry(
        id="m3",
        topic=MemoryTopic.MATH_FORMULATION,
        summary="Variable bounds must be non-negative",
        content="domain=[0, None]",
    )

    stm.put(e1)
    stm.put(e2)
    stm.put(e3)

    # Topic-specific retrieval
    solver_mems = stm.retrieve(topic=MemoryTopic.SOLVER_HEURISTIC)
    assert len(solver_mems) == 2
    assert all(m.topic == MemoryTopic.SOLVER_HEURISTIC for m in solver_mems)

    math_mems = stm.retrieve(topic=MemoryTopic.MATH_FORMULATION)
    assert len(math_mems) == 1
    assert math_mems[0].summary == "Variable bounds must be non-negative"


def test_long_term_memory_sleep_update(tmp_path: Path):
    persist_file = tmp_path / "ltm.json"
    ltm = LongTermMemory(persistence_file=persist_file, half_life_days=30.0)

    # Insert two near-duplicate entries that should cluster during sleep
    e1 = MemoryEntry(
        id="c1",
        topic=MemoryTopic.SOLVER_HEURISTIC,
        summary="Increase CBC solver timeout for large scale problems",
        content="timeLimit=120",
        confidence_score=1.0,
    )
    e2 = MemoryEntry(
        id="c2",
        topic=MemoryTopic.SOLVER_HEURISTIC,
        summary="Increase CBC solver timeout for large problems",
        content="timeLimit=120 in pulp",
        confidence_score=1.2,
    )
    # Distinct entry
    e3 = MemoryEntry(
        id="c3",
        topic=MemoryTopic.SOLVER_HEURISTIC,
        summary="Use interior point solver for dense matrices",
        content="scipy interior-point",
        confidence_score=1.0,
    )

    ltm.record(e1)
    ltm.record(e2)
    ltm.record(e3)

    assert len(ltm._store) == 3

    # Run sleep-time consolidation
    stats = ltm.sleep_update()
    assert stats["merged_count"] >= 1
    assert len(ltm._store) <= 2
    assert persist_file.exists()

    # Verify reloading from disk
    ltm_reloaded = LongTermMemory(persistence_file=persist_file)
    assert len(ltm_reloaded._store) == len(ltm._store)


def test_unified_light_mem_facade(tmp_path: Path):
    persist_file = tmp_path / "unified_light_mem.json"
    mem = LightMem(persistence_file=persist_file)

    mem.record_experience(
        raw_text="Encountered memory error when solving with scipy minimize on dense 1000x1000 matrix",
        summary="Scipy minimize dense matrix memory overflow",
        task_id="mcm_task_01",
    )
    mem.record_experience(
        raw_text="Use sparse matrix representation scipy.sparse.csr_matrix to fix memory overflow",
        summary="Convert to CSR sparse matrix for memory efficiency",
        task_id="mcm_task_01",
    )

    # Recall
    recalled = mem.recall(query="sparse matrix memory")
    assert len(recalled) >= 1
    assert "CSR sparse matrix" in recalled[0].summary or "memory overflow" in recalled[0].summary

    # Sleep update
    stats = mem.sleep_update()
    assert stats["final_entries"] >= 1
