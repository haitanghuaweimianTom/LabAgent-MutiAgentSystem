"""LightMem: Lightweight and Efficient Memory System for LabAgent 2.0.

Inspired by Atkinson-Shiffrin human memory model and ICLR 2026:
"LightMem: Lightweight and Efficient Memory-Augmented Generation" (Fang et al., 2026).

Architecture:
1. SensoryMemory: Pre-compression & topic tagging of raw interaction tokens.
2. TopicAwareSTM: Topic-clustered short-term memory buffers for targeted retrieval.
3. LongTermMemory: Low-latency test-time recording + offline "sleep-time" consolidation.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)


# ============================================================================
# 1. Memory Topic & Entry Data Structures
# ============================================================================

class MemoryTopic(str, Enum):
    SOLVER_HEURISTIC = "solver_heuristic"          # PuLP/SciPy solver parameters, formulation tips
    MATH_FORMULATION = "math_formulation"          # Mathematical IR design, bounds, variables
    LITERATURE_INSIGHT = "literature_insight"      # Key papers, benchmark baselines, code repos
    ERROR_DIAGNOSTIC = "error_diagnostic"          # Traceback, missing packages, syntax fixes
    PEER_CRITIQUE = "peer_critique"                # Peer debriefer insights, defensibility notes
    GENERAL = "general"


@dataclass
class MemoryEntry:
    id: str
    topic: MemoryTopic
    summary: str
    content: str
    timestamp: float = field(default_factory=time.time)
    task_id: str = "default_task"
    confidence_score: float = 1.0
    hit_count: int = 0
    metadata: Dict[str, Any] = field(default_factory=dict)
    tags: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["topic"] = self.topic.value
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> MemoryEntry:
        data_copy = dict(data)
        if isinstance(data_copy.get("topic"), str):
            try:
                data_copy["topic"] = MemoryTopic(data_copy["topic"])
            except ValueError:
                data_copy["topic"] = MemoryTopic.GENERAL
        return cls(**data_copy)


# ============================================================================
# 2. Stage 1: Sensory Memory (Lightweight Pre-compression)
# ============================================================================

class SensoryMemory:
    """Rapidly filters redundant text, extracts core entities, and tags topics."""

    _TOPIC_KEYWORDS = {
        MemoryTopic.SOLVER_HEURISTIC: ["solver", "pulp", "scipy", "optimize", "infeasible", "residual", "cbc", "gap"],
        MemoryTopic.MATH_FORMULATION: ["variable", "constraint", "objective", "domain", "dimension", "mir", "bounds"],
        MemoryTopic.LITERATURE_INSIGHT: ["paper", "baseline", "arxiv", "github", "code", "author", "benchmark", "sota"],
        MemoryTopic.ERROR_DIAGNOSTIC: ["error", "exception", "traceback", "failed", "timeout", "syntax", "crash"],
        MemoryTopic.PEER_CRITIQUE: ["critique", "peer", "debrief", "assumption", "defense", "defensibility", "review"],
    }

    @staticmethod
    def compress_text(text: str, max_chars: int = 500) -> str:
        """Strip boilerplate conversational tokens and compress."""
        if not text:
            return ""
        # Remove common AI preamble/pleasantries
        cleaned = re.sub(
            r"^(The user wants me to|Let me think|Sure|Certainly|Here is|OK)[^\n]*\n+",
            "",
            text.strip(),
            flags=re.IGNORECASE,
        )
        # Collapse multiple whitespace
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        if len(cleaned) <= max_chars:
            return cleaned
        # Keep head and tail if too long
        head = cleaned[: int(max_chars * 0.7)]
        tail = cleaned[-int(max_chars * 0.3) :]
        return f"{head} ... [compressed] ... {tail}"

    @classmethod
    def classify_topic(cls, text: str) -> MemoryTopic:
        """Rule-based topic tagging without calling expensive LLMs."""
        text_lower = text.lower()
        topic_scores: Dict[MemoryTopic, int] = {}
        for topic, keywords in cls._TOPIC_KEYWORDS.items():
            score = sum(1 for kw in keywords if kw in text_lower)
            if score > 0:
                topic_scores[topic] = score

        if not topic_scores:
            return MemoryTopic.GENERAL
        return max(topic_scores, key=lambda t: topic_scores[t])


# ============================================================================
# 3. Stage 2: Topic-Aware Short-Term Memory (STM)
# ============================================================================

class TopicAwareSTM:
    """Manages session-level memory buffers segregated by topic for precise recall."""

    def __init__(self, capacity_per_topic: int = 10) -> None:
        self.capacity = capacity_per_topic
        self._buffers: Dict[MemoryTopic, List[MemoryEntry]] = {
            t: [] for t in MemoryTopic
        }

    def put(self, entry: MemoryEntry) -> None:
        buf = self._buffers[entry.topic]
        # Check for near duplicate summary
        for existing in buf:
            if existing.summary.strip().lower() == entry.summary.strip().lower():
                existing.confidence_score += 0.5
                existing.timestamp = time.time()
                return

        buf.append(entry)
        if len(buf) > self.capacity:
            # Drop least accessed / oldest
            buf.sort(key=lambda x: (x.hit_count, x.timestamp))
            buf.pop(0)

    def retrieve(self, topic: Optional[MemoryTopic] = None, query: str = "", top_k: int = 3) -> List[MemoryEntry]:
        """Retrieve memories relevant to topic and query."""
        candidates: List[MemoryEntry] = []
        if topic is not None and topic in self._buffers:
            candidates = list(self._buffers[topic])
        else:
            for b in self._buffers.values():
                candidates.extend(b)

        if not candidates:
            return []

        # Simple lexical relevance ranking
        if query:
            q_terms = set(re.findall(r"\w+", query.lower()))
            def score(e: MemoryEntry) -> float:
                e_terms = set(re.findall(r"\w+", (e.summary + " " + e.content).lower()))
                overlap = len(q_terms.intersection(e_terms))
                return overlap * 2.0 + e.confidence_score + (e.hit_count * 0.1)
            candidates.sort(key=score, reverse=True)
        else:
            candidates.sort(key=lambda x: (x.confidence_score, x.timestamp), reverse=True)

        selected = candidates[:top_k]
        for e in selected:
            e.hit_count += 1
        return selected

    def clear(self) -> None:
        for b in self._buffers.values():
            b.clear()

    def get_all_entries(self) -> List[MemoryEntry]:
        all_e: List[MemoryEntry] = []
        for b in self._buffers.values():
            all_e.extend(b)
        return all_e


# ============================================================================
# 4. Stage 3: Long-Term Memory with Sleep-Time Update
# ============================================================================

class LongTermMemory:
    """Persistent memory store with offline 'sleep-time' consolidation."""

    def __init__(self, persistence_file: Optional[Path | str] = None, half_life_days: float = 30.0) -> None:
        self.persistence_file = Path(persistence_file) if persistence_file else None
        self.half_life_seconds = half_life_days * 86400.0
        self._store: Dict[str, MemoryEntry] = {}
        self._load()

    def record(self, entry: MemoryEntry) -> None:
        """Online low-latency record: just append/update timestamp in-memory."""
        self._store[entry.id] = entry

    def retrieve(
        self,
        topic: Optional[MemoryTopic] = None,
        query: str = "",
        top_k: int = 5,
        min_confidence: float = 0.3,
    ) -> List[MemoryEntry]:
        """Retrieve historical knowledge with Ebbinghaus time-decay filtering."""
        now = time.time()
        candidates: List[MemoryEntry] = []

        for e in self._store.values():
            if topic is not None and e.topic != topic:
                continue
            # Apply time decay to confidence
            age_s = max(0.0, now - e.timestamp)
            decay = math.exp(-0.693 * age_s / self.half_life_seconds)
            effective_conf = e.confidence_score * decay
            if effective_conf >= min_confidence:
                candidates.append(e)

        if not candidates:
            return []

        if query:
            q_terms = set(re.findall(r"\w+", query.lower()))
            def rank_fn(e: MemoryEntry) -> float:
                text_terms = set(re.findall(r"\w+", (e.summary + " " + e.content).lower()))
                overlap = len(q_terms.intersection(text_terms))
                return overlap * 3.0 + e.confidence_score + e.hit_count * 0.2
            candidates.sort(key=rank_fn, reverse=True)
        else:
            candidates.sort(key=lambda x: (x.confidence_score, x.timestamp), reverse=True)

        selected = candidates[:top_k]
        for e in selected:
            e.hit_count += 1
        return selected

    def sleep_update(self) -> Dict[str, int]:
        """Offline consolidation: deduplicate, merge near-duplicate entries, prune obsolete memories."""
        logger.info("Executing LightMem sleep-time consolidation...")
        initial_count = len(self._store)
        now = time.time()

        # 1. Group by topic
        grouped: Dict[MemoryTopic, List[MemoryEntry]] = {}
        for e in self._store.values():
            grouped.setdefault(e.topic, []).append(e)

        consolidated: Dict[str, MemoryEntry] = {}
        merged_count = 0
        pruned_count = 0

        for topic, entries in grouped.items():
            # Cluster by summary key terms
            clusters: List[List[MemoryEntry]] = []
            for e in entries:
                matched_cluster = False
                e_words = set(re.findall(r"\w{4,}", e.summary.lower()))
                for cluster in clusters:
                    rep_words = set(re.findall(r"\w{4,}", cluster[0].summary.lower()))
                    if e_words and rep_words:
                        jaccard = len(e_words.intersection(rep_words)) / len(e_words.union(rep_words))
                        if jaccard >= 0.5:
                            cluster.append(e)
                            matched_cluster = True
                            break
                if not matched_cluster:
                    clusters.append([e])

            # Merge within clusters
            for cluster in clusters:
                if len(cluster) == 1:
                    entry = cluster[0]
                    # Check time-decay pruning
                    age_s = now - entry.timestamp
                    decay = math.exp(-0.693 * age_s / self.half_life_seconds)
                    if entry.confidence_score * decay >= 0.15:
                        consolidated[entry.id] = entry
                    else:
                        pruned_count += 1
                else:
                    merged_count += len(cluster) - 1
                    # Merge cluster into single representative
                    rep = max(cluster, key=lambda x: (x.hit_count, x.timestamp))
                    total_conf = sum(x.confidence_score for x in cluster)
                    total_hits = sum(x.hit_count for x in cluster)
                    rep.confidence_score = min(5.0, total_conf * 0.8)
                    rep.hit_count = total_hits
                    rep.timestamp = max(x.timestamp for x in cluster)
                    consolidated[rep.id] = rep

        self._store = consolidated
        self._persist()

        stats = {
            "initial_entries": initial_count,
            "final_entries": len(self._store),
            "merged_count": merged_count,
            "pruned_count": pruned_count,
        }
        logger.info("LightMem sleep-time finished: %s", stats)
        return stats

    def _persist(self) -> None:
        if not self.persistence_file:
            return
        self.persistence_file.parent.mkdir(parents=True, exist_ok=True)
        data = {eid: entry.to_dict() for eid, entry in self._store.items()}
        self.persistence_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    def _load(self) -> None:
        if not self.persistence_file or not self.persistence_file.exists():
            return
        try:
            raw = json.loads(self.persistence_file.read_text(encoding="utf-8"))
            for eid, entry_dict in raw.items():
                self._store[eid] = MemoryEntry.from_dict(entry_dict)
        except Exception as e:
            logger.warning("Failed to load persistent LightMem: %s", e)


# ============================================================================
# 5. Unified LightMem Manager Interface
# ============================================================================

class LightMem:
    """Unified Facade for LightMem tripartite architecture."""

    def __init__(self, persistence_file: Optional[Path | str] = None) -> None:
        self.sensory = SensoryMemory()
        self.stm = TopicAwareSTM(capacity_per_topic=10)
        self.ltm = LongTermMemory(persistence_file=persistence_file)

    def record_experience(
        self,
        raw_text: str,
        summary: str,
        topic: Optional[MemoryTopic] = None,
        task_id: str = "default_task",
        tags: Optional[List[str]] = None,
    ) -> MemoryEntry:
        """Online low-latency ingestion path: compress -> tag topic -> store in STM and LTM."""
        compressed = self.sensory.compress_text(raw_text)
        assigned_topic = topic or self.sensory.classify_topic(raw_text + " " + summary)
        entry_id = f"mem_{int(time.time() * 1000)}_{len(self.stm.get_all_entries())}"

        entry = MemoryEntry(
            id=entry_id,
            topic=assigned_topic,
            summary=summary,
            content=compressed,
            task_id=task_id,
            tags=tags or [],
        )

        # Buffer in short-term memory
        self.stm.put(entry)
        # Soft-record in long-term memory
        self.ltm.record(entry)
        return entry

    def recall(
        self,
        query: str,
        topic: Optional[MemoryTopic] = None,
        top_k: int = 3,
    ) -> List[MemoryEntry]:
        """Dual-tier recall: checks STM first; if insufficient, falls back to LTM."""
        stm_results = self.stm.retrieve(topic=topic, query=query, top_k=top_k)
        if len(stm_results) >= top_k:
            return stm_results

        needed = top_k - len(stm_results)
        ltm_results = self.ltm.retrieve(topic=topic, query=query, top_k=needed)

        seen_ids = {e.id for e in stm_results}
        combined = list(stm_results)
        for e in ltm_results:
            if e.id not in seen_ids:
                combined.append(e)
                seen_ids.add(e.id)
        return combined

    def sleep_update(self) -> Dict[str, int]:
        """Trigger offline sleep consolidation."""
        return self.ltm.sleep_update()
