"""PaperSearchPlugin - searches arxiv for relevant papers and injects into prompts.

Takes the problem description, extracts key terms, searches arxiv API,
and returns paper titles + abstracts + authors. This gives the LLM
real literature context so it can find actual research gaps instead
of hallucinating fake citations.

This is the "hard work" layer: the system reads real papers autonomously.
"""

from __future__ import annotations

import logging
import re
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any, Optional

logger = logging.getLogger(__name__)

ARXIV_API = "http://export.arxiv.org/api/query"
NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}


def _extract_search_terms(problem: str, max_terms: int = 6) -> list[str]:
    """Extract key search terms from the problem description."""
    # Common domain mappings
    domain_terms = {
        "共享单车": "bike sharing",
        "潮汐": "rebalancing",
        "供需": "demand supply",
        "调度": "scheduling",
        "搬运": "repositioning",
        "车辆": "vehicle",
        "成本": "cost optimization",
        "等待": "waiting time",
        "损耗": "wear deterioration",
        "多目标": "multi-objective",
        "协同": "cooperative",
        "可扩展": "scalable",
        "算法": "algorithm",
        "强化学习": "reinforcement learning",
        "深度学习": "deep learning",
        "优化": "optimization",
        "网络": "network",
        "预测": "forecasting",
        "分配": "allocation",
        "路由": "routing",
    }
    terms = []
    problem_lower = problem.lower()
    # Extract Chinese terms and map to English
    for cn, en in domain_terms.items():
        if cn in problem_lower:
            terms.append(en)
    # Extract English terms directly
    en_words = re.findall(r"[a-zA-Z]{3,}", problem)
    for w in en_words:
        if w.lower() not in {"the", "and", "for", "with", "using", "based"}:
            terms.append(w.lower())
    # Add general terms if too few
    if len(terms) < 3:
        terms.extend(["optimization", "algorithm"])
    return terms[:max_terms]


def _search_arxiv(query: str, max_results: int = 8) -> list[dict]:
    """Search arxiv API and return list of paper dicts."""
    params = urllib.parse.urlencode({
        "search_query": f"all:{query}",
        "start": 0,
        "max_results": max_results,
        "sortBy": "relevance",
        "sortOrder": "descending",
    })
    url = f"{ARXIV_API}?{params}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "LabAgent/1.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read()
    except Exception as e:
        logger.warning("arxiv API failed: %s", e)
        return []
    root = ET.fromstring(data)
    papers = []
    for entry in root.findall("atom:entry", NS):
        title = entry.find("atom:title", NS)
        summary = entry.find("atom:summary", NS)
        published = entry.find("atom:published", NS)
        authors = [a.find("atom:name", NS).text for a in entry.findall("atom:author", NS)]
        link = entry.find("atom:id", NS)
        if title is None or summary is None:
            continue
        papers.append({
            "title": (title.text or "").strip().replace("\n", " "),
            "abstract": (summary.text or "").strip().replace("\n", " ")[:500],
            "authors": authors[:3],
            "year": (published.text or "")[:4] if published is not None else "",
            "url": (link.text or "") if link is not None else "",
        })
    return papers


def build_literature_block(papers: list[dict], language: str = "zh") -> str:
    """Format papers as a prompt-injectable literature review block."""
    if not papers:
        return "_(No papers found from arxiv)_"
    if language == "en":
        header = "[Recent Papers from arxiv — analyze gaps for novelty]"
        task = [
            "**Your task**:",
            "1. Analyse the **methods and limitations** of the papers above "
            "(1-2 weaknesses per paper)",
            "2. Identify **common gaps**: which problems remain unsolved? which "
            "assumptions are questionable?",
            "3. Propose **1 novel research direction** based on the gaps (not a "
            "repackaging of existing methods)",
            "4. Explain why your direction is better than the methods above "
            "(concrete advantages)",
            "",
            "**Don't**: just list the papers; invent papers that don't exist; say "
            "only that 'more research is needed'",
            "**Do**: point out concretely which paper's which assumption/method has "
            "which problem, and how your method solves it",
        ]
    else:
        header = "【Recent Papers from arxiv — analyze gaps for novelty】"
        task = [
            "**你的任务**:",
            "1. 分析上述论文的**方法和局限**(每个论文找1-2个不足)",
            "2. 找出**共同缺口**:哪些问题没人解决?哪些假设不合理?",
            "3. 基于缺口提出**1个新颖的研究方向**(不是已有方法的拼装)",
            "4. 说明你的方向为什么比上述方法更好(具体优势)",
            "",
            "**不要**:简单罗列论文;编造不存在的论文;只说'需要更多研究'这种空话",
            "**要**:具体指出哪个论文的哪个假设/方法有什么问题,你的方法如何解决",
        ]
    lines = [header, ""]
    for i, p in enumerate(papers, 1):
        authors_str = ", ".join(p["authors"][:2])
        if len(p["authors"]) > 2:
            authors_str += " et al."
        lines.append(f"{i}. **{p['title']}** ({p['year']})")
        lines.append(f"   Authors: {authors_str}")
        lines.append(f"   {p['abstract'][:300]}...")
        lines.append(f"   URL: {p['url']}")
        lines.append("")
    lines.extend(task)
    return "\n".join(lines)


class PaperSearchPlugin:
    name = "paper_search"
    inject = []

    def __init__(self, max_papers: int = 8) -> None:
        self._max = max_papers
        self._ctx = None

    def setup(self, ctx) -> None:
        self._ctx = ctx
        ctx.on("step/start", lambda p: self._on_step_start(p))
        logger.info("paper-search: ready (max_papers=%d)", self._max)

    def _on_step_start(self, payload: dict[str, Any]) -> None:
        if payload.get("step") != "research":
            return
        problem = payload.get("problem", "")
        if not problem:
            return
        terms = _extract_search_terms(problem)
        query = " AND ".join(terms[:4])
        logger.info("paper-search: searching arxiv for '%s'", query)
        papers = _search_arxiv(query, self._max)
        logger.info("paper-search: found %d papers", len(papers))
        block = build_literature_block(papers, language=getattr(self, '_language', 'zh'))
        if self._ctx is not None:
            self._ctx.emit("paper_search/results", {
                "query": query,
                "papers": papers,
                "block": block,
            })

    def search_with_papers(self, problem: str, language: str = "zh") -> tuple[str, list[dict]]:
        """Return (formatted literature block, raw paper records)."""
        terms = _extract_search_terms(problem)
        query = " AND ".join(terms[:4])
        papers = _search_arxiv(query, self._max)
        return build_literature_block(papers, language=language), papers

    def search_for_problem(self, problem: str) -> str:
        """Search arxiv for a problem and return the formatted literature block."""
        return self.search_with_papers(problem)[0]
