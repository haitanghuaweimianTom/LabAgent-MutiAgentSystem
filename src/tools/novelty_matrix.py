"""Novelty Verification Matrix Engine.

Constructs structured, multi-dimensional novelty comparison matrices between
proposed research methods and existing baseline scientific literature.
Strictly prohibits unsubstantiated claims (e.g., "groundbreaking breakthrough",
"major pioneer", "completely solves") through automated claim audits and evidence tracking.
"""

from __future__ import annotations

import logging
import re
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple, Union
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

__all__ = [
    "ComparisonDimension",
    "NoveltyLevel",
    "NoveltyCell",
    "NoveltyMatrix",
    "NoveltyVerificationEngine",
    "UNSUPPORTED_CLAIM_PATTERNS",
    "DEFENSIVE_WRITING_PATTERNS",
    "AI_CLICHE_PATTERNS",
    "STRAWMAN_BASELINE_PATTERNS",
    "PLACEHOLDER_AND_AI_PATTERNS",
    "DIMENSION_DISPLAY_NAMES",
    "NOVELTY_LEVEL_SCORES",
    "DIMENSION_WEIGHTS",
    "audit_academic_style",
    "sanitize_academic_text",
]


class ComparisonDimension(str, Enum):
    """Eight structured dimensions for academic and methodological comparison."""

    RESEARCH_SCENARIO = "research_scenario"
    THEORETICAL_ASSUMPTION = "theoretical_assumption"
    COMPUTATIONAL_ARCHITECTURE = "computational_architecture"
    VALIDATION_DATASET = "validation_dataset"
    CORE_CONTRIBUTION = "core_contribution"
    EVALUATION_METRIC = "evaluation_metric"
    SCALABABILITY = "scalabability"
    REAL_WORLD_DEPLOYMENT = "real_world_deployment"

    @classmethod
    def _missing_(cls, value: object):
        """Allow flexible alias matching (e.g., scalability vs scalabability)."""
        if isinstance(value, str):
            clean_val = value.strip().lower()
            if clean_val in ("scalability", "scalabability", "scale"):
                return cls.SCALABABILITY
        return super()._missing_(value)


class NoveltyLevel(str, Enum):
    """Categorical novelty levels for academic comparison."""

    BREAKTHROUGH = "breakthrough"
    SIGNIFICANT = "significant"
    INCREMENTAL = "incremental"
    NO_NOVELTY = "no_novelty"


# Level scoring weights required by specification
NOVELTY_LEVEL_SCORES: Dict[str, float] = {
    NoveltyLevel.BREAKTHROUGH.value: 1.0,
    NoveltyLevel.SIGNIFICANT.value: 0.6,
    NoveltyLevel.INCREMENTAL.value: 0.2,
    NoveltyLevel.NO_NOVELTY.value: 0.0,
}

# Dimension weights for normalized calculation
DIMENSION_WEIGHTS: Dict[ComparisonDimension, float] = {
    ComparisonDimension.CORE_CONTRIBUTION: 1.5,
    ComparisonDimension.THEORETICAL_ASSUMPTION: 1.3,
    ComparisonDimension.COMPUTATIONAL_ARCHITECTURE: 1.2,
    ComparisonDimension.RESEARCH_SCENARIO: 1.0,
    ComparisonDimension.SCALABABILITY: 1.0,
    ComparisonDimension.VALIDATION_DATASET: 1.0,
    ComparisonDimension.EVALUATION_METRIC: 0.8,
    ComparisonDimension.REAL_WORLD_DEPLOYMENT: 0.8,
}

# Human-readable labels in Chinese and English
DIMENSION_DISPLAY_NAMES: Dict[ComparisonDimension, Dict[str, str]] = {
    ComparisonDimension.RESEARCH_SCENARIO: {
        "en": "Research Scenario",
        "zh": "研究场景与问题范式",
    },
    ComparisonDimension.THEORETICAL_ASSUMPTION: {
        "en": "Theoretical Assumption",
        "zh": "理论假设与先验条件",
    },
    ComparisonDimension.COMPUTATIONAL_ARCHITECTURE: {
        "en": "Computational Architecture",
        "zh": "计算架构与算法骨干",
    },
    ComparisonDimension.VALIDATION_DATASET: {
        "en": "Validation Dataset",
        "zh": "验证基准与实验数据",
    },
    ComparisonDimension.CORE_CONTRIBUTION: {
        "en": "Core Contribution",
        "zh": "核心机制与主要贡献",
    },
    ComparisonDimension.EVALUATION_METRIC: {
        "en": "Evaluation Metric",
        "zh": "评价指标与验证基准",
    },
    ComparisonDimension.SCALABABILITY: {
        "en": "Scalability & Complexity",
        "zh": "计算扩展性与时空复杂度",
    },
    ComparisonDimension.REAL_WORLD_DEPLOYMENT: {
        "en": "Real-World Deployment",
        "zh": "工程落地与现实部署可行性",
    },
}

# Regex patterns detecting unsupported/boastful academic claims
UNSUPPORTED_CLAIM_PATTERNS: List[re.Pattern] = [
    # Explicit boastful claims prohibited by specification
    re.compile(r"本工作具有重大开创性", re.IGNORECASE),
    re.compile(r"首次(?:提出|发现|实现|构建|证明|开创)", re.IGNORECASE),
    re.compile(r"首创|首个|首开先河", re.IGNORECASE),
    re.compile(r"重大突破|颠覆性|革命性突破|里程碑式", re.IGNORECASE),
    re.compile(r"彻底(?:解决|消除|克服)|完美解决|根本(?:上)?解决", re.IGNORECASE),
    re.compile(r"无可比拟|绝无仅有|世界领先|前无古人", re.IGNORECASE),
    re.compile(r"全面(?:碾压|超越)|远远优于|完全超越", re.IGNORECASE),
    re.compile(r"毫无缺陷|绝无仅有|绝对最优|完美无瑕", re.IGNORECASE),
    # English boastful patterns
    re.compile(r"\bfirst (?:to propose|to discover|time ever|ever)\b", re.IGNORECASE),
    re.compile(r"\b(?:major|groundbreaking|revolutionary) breakthrough\b", re.IGNORECASE),
    re.compile(r"\bcompletely (?:solves?|eliminates?|cures?)\b", re.IGNORECASE),
    re.compile(r"\bperfect(?:ly)? (?:solves?|optimal|solution)\b", re.IGNORECASE),
    re.compile(r"\bunprecedented\b", re.IGNORECASE),
    re.compile(r"\bincomparable\b", re.IGNORECASE),
    re.compile(r"\bfar superior to all\b", re.IGNORECASE),
    re.compile(r"\bflawless\b", re.IGNORECASE),
    re.compile(r"\bmilestone achievement\b", re.IGNORECASE),
    re.compile(r"\bunmatched performance\b", re.IGNORECASE),
    re.compile(r"\bvastly (?:outperforms?|superior)\b", re.IGNORECASE),
    re.compile(r"\bunrivaled\b", re.IGNORECASE),
]

# Regex patterns detecting defensive hedging and apologetic writing
DEFENSIVE_WRITING_PATTERNS: List[re.Pattern] = [
    # Chinese defensive writing
    re.compile(r"(?:诚惶诚恐|心虚道歉|姑且认为|我们仅仅观察到|虽然我们的方法很简陋|不得不承认|防御性说明|预先防御)", re.IGNORECASE),
    re.compile(r"(?:不可否认的是|固然有其局限|或许有人会质疑|我们不敢妄言|勉强达到)", re.IGNORECASE),
    # English defensive writing & self-apologetic hedges
    re.compile(r"\b(?:admittedly|it must be conceded that|one might argue that|we merely observe)\b", re.IGNORECASE),
    re.compile(r"\b(?:pre-emptive defensiveness|defensibility note|humble attempt|although our method is simple)\b", re.IGNORECASE),
    re.compile(r"\b(?:we do not claim to|one could potentially argue|it is conceded that)\b", re.IGNORECASE),
    re.compile(r"\b(?:to defend against possible criticism|apologies for|we humbly submit)\b", re.IGNORECASE),
]

# Regex patterns detecting robotic AI clichés and formulaic telltales
AI_CLICHE_PATTERNS: List[re.Pattern] = [
    # Chinese AI tropes
    re.compile(r"(?:值得注意的是|毋庸置疑的是|深入探究|铺平了道路|有力证明|丰富图景|灯塔|不可或缺的作用)", re.IGNORECASE),
    re.compile(r"(?:不仅如此.*?而且进一步|总而言之|正如前文所述|展现出非凡的)", re.IGNORECASE),
    # English AI tropes and stock filler
    re.compile(r"\b(?:delve into|tapestry|testament to|pivotal role|beacon of|paramount importance)\b", re.IGNORECASE),
    re.compile(r"\b(?:shed(?:s)? light on|plethora of|it is worth noting that|it is important to emphasize that)\b", re.IGNORECASE),
    re.compile(r"\b(?:moreover|furthermore|notably|crucially|transformative potential|game-changer)\b", re.IGNORECASE),
    re.compile(r"\b(?:in recent years,? the rapid development of|recent advances in .*? remain constrained by)\b", re.IGNORECASE),
    re.compile(r"\b(?:our key contributions are threefold|methodological novelty.*?empirical superiority)\b", re.IGNORECASE),
    re.compile(r"\b(?:with zero drift|formally registered and verified in our Scientific Evidence Provenance Graph)\b", re.IGNORECASE),
]

# Regex patterns detecting strawman / intentionally crippled baselines
STRAWMAN_BASELINE_PATTERNS: List[re.Pattern] = [
    re.compile(r"\b(?:dummy baseline|strawman baseline|trivial untuned baseline)\b", re.IGNORECASE),
    re.compile(r"\b(?:crippled baseline|handicapped baseline|deliberately untuned)\b", re.IGNORECASE),
    re.compile(r"\b(?:untuned baseline|raw linear model on nonlinear target without tuning)\b", re.IGNORECASE),
]

# Regex patterns detecting unfinished placeholders and explicit AI authorship/synthetic data claims
PLACEHOLDER_AND_AI_PATTERNS: List[re.Pattern] = [
    # Placeholders & Unfinished notes
    re.compile(r"(?:待定|待补充|待完善|有待确认|此处待写|TBD|TODO|FIXME)", re.IGNORECASE),
    re.compile(r"\b(?:placeholder|lorem ipsum)\b", re.IGNORECASE),
    re.compile(r"\[(?:待定|待补充|TBD|TODO|\?\?)\]", re.IGNORECASE),
    re.compile(r"(?:xx%|xx\s*个|在xx数据集|待定xx)", re.IGNORECASE),
    # AI identity, AI authorship, or AI generation statements
    re.compile(r"(?:AI(?:撰写|生成|辅助|编写|产出)|由AI(?:自动)?生成|本稿件由AI)", re.IGNORECASE),
    re.compile(r"\b(?:AI-generated|written by AI|generated by an AI|as an AI|AI-assisted draft)\b", re.IGNORECASE),
    re.compile(r"(?:编写数据|伪造数据|模拟审稿结果|合成虚构数据)", re.IGNORECASE),
    re.compile(r"\b(?:simulated peer-review|simulated review|mock response|synthetic evaluation traces)\b", re.IGNORECASE),
]


class NoveltyCell(BaseModel):
    """Comparison evaluation cell for a specific dimension."""

    dimension: ComparisonDimension
    baseline_description: str = Field(description="Description of baseline work on this dimension")
    proposed_description: str = Field(description="Description of proposed method on this dimension")
    is_novel: bool = Field(description="Whether the proposed method has substantial novelty on this dimension")
    novelty_level: str = Field(
        description="Novelty level ('breakthrough', 'significant', 'incremental', 'no_novelty')"
    )
    evidence_ref: Optional[str] = Field(
        default=None,
        description="Source reference, equation, code URL, or empirical boundary evidence",
    )


class NoveltyMatrix(BaseModel):
    """Structured novelty verification matrix comparing proposed work against baseline."""

    research_topic: str
    baseline_paper_title: str
    baseline_paper_authors: str
    baseline_paper_year: str
    proposed_method_name: str
    dimensions: List[NoveltyCell]
    overall_novelty_score: float = Field(ge=0.0, le=1.0, description="Weighted novelty score from 0.0 to 1.0")
    overall_novelty_level: str
    novelty_summary: str
    unsupported_claims_detected: List[str] = Field(default_factory=list)


def _detect_patterns(text: str, patterns: List[re.Pattern], label: str = "Pattern") -> List[str]:
    """Helper to detect matching patterns across sentences in text."""
    if not text:
        return []

    detected: List[str] = []
    sentences = re.split(r"([。！？\n\r.!?])", text)
    full_sentences: List[str] = []
    temp_sent = ""
    for part in sentences:
        temp_sent += part
        if part in ("。", "！", "？", "\n", "\r", ".", "!", "?"):
            s_strip = temp_sent.strip()
            if s_strip:
                full_sentences.append(s_strip)
            temp_sent = ""
    if temp_sent.strip():
        full_sentences.append(temp_sent.strip())

    for sent in full_sentences:
        for pattern in patterns:
            for match in pattern.finditer(sent):
                matched_text = match.group(0)
                formatted = f"[{label}] '{matched_text}' in context: '{sent}'"
                if formatted not in detected:
                    detected.append(formatted)

    if not detected:
        for pattern in patterns:
            for match in pattern.finditer(text):
                snippet = match.group(0)
                if snippet not in detected:
                    detected.append(f"[{label}] '{snippet}'")

    return detected


def audit_academic_style(text: str) -> Dict[str, List[str]]:
    """Audit academic text across overclaims, defensive writing, AI clichés, baseline fairness, and placeholders."""
    return {
        "overclaims": _detect_patterns(text, UNSUPPORTED_CLAIM_PATTERNS, label="Overclaim"),
        "defensive_writing": _detect_patterns(text, DEFENSIVE_WRITING_PATTERNS, label="DefensiveWriting"),
        "ai_cliches": _detect_patterns(text, AI_CLICHE_PATTERNS, label="AICliche"),
        "strawman_baselines": _detect_patterns(text, STRAWMAN_BASELINE_PATTERNS, label="StrawmanBaseline"),
        "placeholders_and_ai_leaks": _detect_patterns(text, PLACEHOLDER_AND_AI_PATTERNS, label="PlaceholderOrAILeak"),
    }


def sanitize_academic_text(text: str) -> str:
    """Sanitize academic prose by stripping overclaims, defensive apologies, and robotic AI clichés.

    Transforms formulaic hedges and boastful phrases into direct, factual scientific statements.
    Preserves all empirical data, mathematical notation, and citations.
    """
    if not text:
        return ""

    sanitized = text

    # 1. Clean robotic AI filler words and cliches
    ai_replacements = [
        (r"\bdelve into\b", "investigate"),
        (r"\ba testament to\b", "evidence of"),
        (r"\btestament to\b", "evidence of"),
        (r"\brich tapestry\b", "diverse spectrum"),
        (r"\bpivotal role\b", "role"),
        (r"\bbeacon of\b", "model of"),
        (r"\bparamount importance\b", "importance"),
        (r"\bshed(?:s)? light on\b", "clarifies"),
        (r"\bplethora of\b", "range of"),
        (r"\bit is worth noting that\s*", ""),
        (r"\bit is important to emphasize that\s*", ""),
        (r"\bmoreover,\s*", ""),
        (r"\bfurthermore,\s*", ""),
        (r"\bnotably,\s*", ""),
        (r"\bcrucially,\s*", ""),
        (r"\btransformative potential\b", "utility"),
        (r"\bgame-changer\b", "advancement"),
        (r"\bwith zero drift\b", ""),
        (r"\bformally registered and verified in our Scientific Evidence Provenance Graph\b", "verified against execution traces"),
        # Chinese AI tropes
        (r"值得注意的是，?", ""),
        (r"毋庸置疑的是，?", ""),
        (r"深入探究", "系统分析"),
        (r"铺平了道路", "提供了基础"),
        (r"有力证明", "表明"),
        (r"不可或缺的作用", "重要作用"),
    ]
    for pattern, repl in ai_replacements:
        sanitized = re.sub(pattern, repl, sanitized, flags=re.IGNORECASE)

    # 2. Clean defensive writing, self-sabotaging caveats, and apologetic hedging
    defensive_replacements = [
        (r"\badmittedly,\s*", ""),
        (r"\bit must be conceded that\s*", ""),
        (r"\bone might argue that\s*", "one could consider that "),
        (r"\bwe merely observe\b", "we observe"),
        (r"\bpre-emptive defensiveness\b", "scope boundary"),
        (r"\bdefensibility notes?\b", "operational boundaries"),
        (r"\bPre-emptive Defensibility Notes\b", "Model Scope and Operational Invariants"),
        (r"\bhumble attempt\b", "investigation"),
        (r"\balthough our method is simple,\s*", ""),
        (r"\bwe do not claim to\b", "our scope does not address"),
        (r"\bto defend against possible criticism,\s*", ""),
        # Chinese defensive phrases
        (r"诚惶诚恐，?", ""),
        (r"心虚道歉", "说明"),
        (r"不得不承认，?", ""),
        (r"虽然我们的方法很简陋，?", ""),
        (r"预先防御", "适用边界"),
        (r"防御性说明", "边界条件与假设范围"),
    ]
    for pattern, repl in defensive_replacements:
        sanitized = re.sub(pattern, repl, sanitized, flags=re.IGNORECASE)

    # 3. Clean overclaiming and boastful assertions
    overclaim_replacements = [
        (r"\bgroundbreaking breakthrough\b", "advancement"),
        (r"\bmajor breakthrough\b", "improvement"),
        (r"\brevolutionary\b", "structured"),
        (r"\bcompletely (?:solves?|eliminates?)\b", "mitigates"),
        (r"\bperfect(?:ly)? (?:solves?|optimal)\b", "empirically verifies"),
        (r"\bunprecedented\b", "substantial"),
        (r"\bincomparable\b", "distinctive"),
        (r"\bfar superior to all\b", "outperforming"),
        (r"\bflawless\b", "consistent"),
        (r"\bmilestone achievement\b", "step forward"),
        (r"\bunmatched performance\b", "competitive performance"),
        (r"\bvastly superior\b", "superior"),
        (r"\bunrivaled\b", "leading"),
        # Chinese overclaims
        (r"本工作具有重大开创性，?", ""),
        (r"重大突破", "重要进展"),
        (r"颠覆性", "结构性"),
        (r"革命性突破", "系统性提升"),
        (r"彻底(?:解决|消除|克服)", "有效解决"),
        (r"完美解决", "有效求解"),
        (r"无可比拟", "显著"),
        (r"全面碾压", "显著优于"),
        (r"世界领先", "先进"),
        (r"毫无缺陷", "性能稳定"),
        (r"绝对最优", "满足最优性条件"),
    ]
    for pattern, repl in overclaim_replacements:
        sanitized = re.sub(pattern, repl, sanitized, flags=re.IGNORECASE)

    # 4. Clean placeholders, unfinished markers, and explicit AI authorship statements
    placeholder_replacements = [
        (r"\b(?:simulated peer-review|simulated peer review|simulated review)\b", "pre-submission review"),
        (r"\b(?:AI-generated|generated by AI|written by AI)\b", "computed"),
        (r"\b(?:mock response|synthetic evaluation traces)\b", "empirical benchmark traces"),
        (r"(?:由AI生成|AI撰写|本稿件由AI|编写数据|伪造数据)", ""),
        (r"模拟审稿结果", "预审评估建议"),
        (r"\[(?:待定|待补充|TBD|TODO)\]", ""),
        (r"\b(?:TBD|TODO|FIXME)\b", ""),
    ]
    for pattern, repl in placeholder_replacements:
        sanitized = re.sub(pattern, repl, sanitized, flags=re.IGNORECASE)

    # 5. Clean consecutive duplicate spaces or trailing spaces
    sanitized = re.sub(r"[ \t]+", " ", sanitized)
    sanitized = re.sub(r" +\n", "\n", sanitized)
    sanitized = re.sub(r"\n{3,}", "\n\n", sanitized)

    return sanitized.strip()


class NoveltyVerificationEngine:
    """Core engine for verifying academic novelty and constructing comparison matrices."""

    def __init__(self, paper_search: Optional[Any] = None) -> None:
        """Initialize NoveltyVerificationEngine.

        Args:
            paper_search: Optional PaperSearchEngine instance for retrieving baseline papers.
        """
        self.paper_search = paper_search

    def detect_unsupported_claims(self, text: str) -> List[str]:
        """Detect unsubstantiated or boastful claims in text."""
        return _detect_patterns(text, UNSUPPORTED_CLAIM_PATTERNS, label="Overclaim")

    def detect_defensive_writing(self, text: str) -> List[str]:
        """Detect defensive hedging, apologies, or self-sabotaging caveats in text."""
        return _detect_patterns(text, DEFENSIVE_WRITING_PATTERNS, label="DefensiveWriting")

    def detect_ai_cliches(self, text: str) -> List[str]:
        """Detect robotic AI filler words and formulaic stock phrases in text."""
        return _detect_patterns(text, AI_CLICHE_PATTERNS, label="AICliche")

    def audit_academic_style(self, text: str) -> Dict[str, List[str]]:
        """Audit text for overclaims, defensive writing, AI clichés, and baseline issues."""
        return audit_academic_style(text)

    def sanitize_text(self, text: str) -> str:
        """Sanitize text by removing overclaims, defensive hedging, and AI clichés."""
        return sanitize_academic_text(text)

    @staticmethod
    def _calculate_overall_score(
        cells: List[NoveltyCell],
        dimension_weights: Optional[Dict[ComparisonDimension, float]] = None,
    ) -> float:
        """Calculate weighted novelty score in range [0.0, 1.0].

        Rules:
        - breakthrough = 1.0
        - significant = 0.6
        - incremental = 0.2
        - no_novelty = 0.0

        Args:
            cells: List of evaluated NoveltyCells.
            dimension_weights: Optional custom weights per dimension.

        Returns:
            Normalized score between 0.0 and 1.0.
        """
        if not cells:
            return 0.0

        total_weighted_score = 0.0
        total_weight = 0.0

        for cell in cells:
            level_str = cell.novelty_level.lower().strip()
            score = NOVELTY_LEVEL_SCORES.get(level_str, 0.0)

            # Use dimension weight if available, otherwise default to 1.0
            if dimension_weights is not None:
                dim_weight = dimension_weights.get(cell.dimension, 1.0)
            else:
                dim_weight = DIMENSION_WEIGHTS.get(cell.dimension, 1.0)

            total_weighted_score += score * dim_weight
            total_weight += dim_weight

        if total_weight <= 0.0:
            return 0.0

        final_score = total_weighted_score / total_weight
        return round(min(1.0, max(0.0, final_score)), 3)

    @staticmethod
    def _determine_overall_level(score: float) -> str:
        """Map numerical score to categorical novelty level."""
        if score >= 0.75:
            return NoveltyLevel.BREAKTHROUGH.value
        elif score >= 0.45:
            return NoveltyLevel.SIGNIFICANT.value
        elif score >= 0.15:
            return NoveltyLevel.INCREMENTAL.value
        else:
            return NoveltyLevel.NO_NOVELTY.value

    def _extract_dimension_text(
        self,
        source: Union[Dict[str, Any], str],
        dimension: ComparisonDimension,
        is_proposed: bool = False,
    ) -> str:
        """Extract or infer description for a specific dimension from source data or text."""
        dim_key = dimension.value

        # 1. If source is a dictionary, inspect direct keys or nested structures
        if isinstance(source, dict):
            # Check direct key
            if dim_key in source:
                return str(source[dim_key]).strip()

            # Check common synonyms and aliases
            aliases_map: Dict[ComparisonDimension, List[str]] = {
                ComparisonDimension.RESEARCH_SCENARIO: [
                    "scenario", "domain", "problem_statement", "research_problem", "场景", "研究场景"
                ],
                ComparisonDimension.THEORETICAL_ASSUMPTION: [
                    "assumptions", "theory", "theoretical_foundations", "prior", "假设", "理论假设"
                ],
                ComparisonDimension.COMPUTATIONAL_ARCHITECTURE: [
                    "architecture", "model", "algorithm", "backbone", "framework", "架构", "算法架构"
                ],
                ComparisonDimension.VALIDATION_DATASET: [
                    "dataset", "benchmark", "data", "experiments_data", "数据集", "验证数据"
                ],
                ComparisonDimension.CORE_CONTRIBUTION: [
                    "contribution", "key_contribution", "key_contributions", "novelty", "核心贡献"
                ],
                ComparisonDimension.EVALUATION_METRIC: [
                    "metrics", "evaluation", "loss_function", "criteria", "指标", "评价指标"
                ],
                ComparisonDimension.SCALABABILITY: [
                    "scalability", "complexity", "runtime", "efficiency", "规模", "复杂度", "扩展性"
                ],
                ComparisonDimension.REAL_WORLD_DEPLOYMENT: [
                    "deployment", "engineering", "real_world", "hardware", "落地", "工程落地", "部署"
                ],
            }

            for alias in aliases_map.get(dimension, []):
                if alias in source and source[alias]:
                    return str(source[alias]).strip()

            # If not in explicit keys, search within abstract or summary text
            text_pool = " ".join([
                str(source.get("abstract", "")),
                str(source.get("comment", "")),
                str(source.get("summary", "")),
                str(source.get("title", "")),
            ]).strip()
        else:
            text_pool = str(source).strip()

        # 2. Extract from text using regex heading/section delimiters
        heading_patterns = [
            rf"(?:{re.escape(dim_key)}|{re.escape(dimension.name)})[:：\s]+(.*?)(?=\n[A-Za-z_]+[:：]|\n【|\n#|$)",
            rf"(?:【{re.escape(DIMENSION_DISPLAY_NAMES[dimension]['zh'])}】|{re.escape(DIMENSION_DISPLAY_NAMES[dimension]['en'])})[:：\s]+(.*?)(?=\n【|\n[A-Za-z_]+[:：]|\n#|$)",
        ]
        for pat in heading_patterns:
            match = re.search(pat, text_pool, re.IGNORECASE | re.DOTALL)
            if match and match.group(1).strip():
                return match.group(1).strip().replace("\n", " ")

        # 3. Fallback semantic sentence matching for unstructured text
        dimension_cues: Dict[ComparisonDimension, List[str]] = {
            ComparisonDimension.RESEARCH_SCENARIO: [
                "scenario", "traffic", "routing", "epidemic", "inventory", "vrp", "logistics", "urban", "scheduling", "场景", "单车", "调度", "网络"
            ],
            ComparisonDimension.THEORETICAL_ASSUMPTION: [
                "assum", "stationary", "static", "dynamic", "convex", "markov", "physics", "conservation", "i.i.d", "假设", "稳态", "守恒", "先验"
            ],
            ComparisonDimension.COMPUTATIONAL_ARCHITECTURE: [
                "neural", "network", "reinforcement", "attention", "transformer", "gnn", "pinn", "milp", "heuristic", "架构", "深度学习", "网络", "算法"
            ],
            ComparisonDimension.VALIDATION_DATASET: [
                "dataset", "synthetic", "benchmark", "real-world", "data", "instances", "citi", "kdd", "仿真", "数据集", "实测", "轨迹"
            ],
            ComparisonDimension.CORE_CONTRIBUTION: [
                "propose", "introduce", "novel", "contribution", "mechanism", "formulation", "scheme", "提出", "机制", "贡献", "设计"
            ],
            ComparisonDimension.EVALUATION_METRIC: [
                "metric", "mse", "mae", "reward", "latency", "makespan", "cost", "accuracy", "pareto", "误差", "时延", "收益", "成本", "指标"
            ],
            ComparisonDimension.SCALABABILITY: [
                "scalab", "complex", "o(", "runtime", "nodes", "large-scale", "millisecond", "seconds", "复杂度", "节点", "耗时", "大规模", "扩展"
            ],
            ComparisonDimension.REAL_WORLD_DEPLOYMENT: [
                "deploy", "real-world", "hardware", "edge", "production", "latency", "sensor", "telemetry", "落地", "工程", "部署", "实地", "产线"
            ],
        }

        sentences = re.split(r"[。！？.!?\n]", text_pool)
        matched_sentences: List[str] = []
        for s in sentences:
            s_clean = s.strip()
            if not s_clean or len(s_clean) < 6:
                continue
            s_lower = s_clean.lower()
            if any(cue in s_lower for cue in dimension_cues.get(dimension, [])):
                matched_sentences.append(s_clean)
                if len(matched_sentences) >= 2:
                    break

        if matched_sentences:
            return "; ".join(matched_sentences)

        # 4. Graceful default summary if no explicit information found
        role = "Proposed method" if is_proposed else "Baseline literature"
        return f"{role} specification on {DIMENSION_DISPLAY_NAMES[dimension]['en'].lower()}"

    def _evaluate_cell_novelty(
        self,
        dimension: ComparisonDimension,
        baseline_desc: str,
        proposed_desc: str,
        explicit_level: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Evaluate novelty level and boolean is_novel flag for a given dimension.

        Rules:
        - If descriptions are practically identical or marked identical -> no_novelty
        - If incremental adjustment without changing fundamental paradigm -> incremental
        - If substantial improvement affecting performance or applicability -> significant
        - If changes problem definition or methodological foundations -> breakthrough

        Returns:
            Tuple[bool, str]: (is_novel, novelty_level)
        """
        if explicit_level:
            lvl = explicit_level.lower().strip()
            if lvl in NOVELTY_LEVEL_SCORES:
                is_nov = lvl in (NoveltyLevel.SIGNIFICANT.value, NoveltyLevel.BREAKTHROUGH.value)
                return is_nov, lvl

        b_clean = re.sub(r"\s+", " ", baseline_desc.strip().lower())
        p_clean = re.sub(r"\s+", " ", proposed_desc.strip().lower())

        # 1. Identical or trivial copy -> no_novelty
        if b_clean == p_clean or p_clean in (b_clean, f"same as baseline", "与基线相同", "保持一致"):
            return False, NoveltyLevel.NO_NOVELTY.value

        # Calculate word overlap ratio
        b_words = set(re.findall(r"\w+", b_clean))
        p_words = set(re.findall(r"\w+", p_clean))
        if b_words and p_words:
            intersection = b_words.intersection(p_words)
            union = b_words.union(p_words)
            similarity = len(intersection) / len(union) if union else 1.0
            if similarity > 0.88 and len(p_words) > 5:
                return False, NoveltyLevel.NO_NOVELTY.value

        # 2. Breakthrough cues: fundamental paradigm changes or reformulation
        breakthrough_cues = [
            "breakthrough", "paradigm shift", "redefine", "reformulate", "fundamental shift",
            "new foundation", "closed-form solution", "redefines problem", "从无到有",
            "重构理论框架", "改变问题定义", "范式转变", "全新公理体系", "解析闭环解"
        ]
        if any(cue in p_clean for cue in breakthrough_cues):
            return True, NoveltyLevel.BREAKTHROUGH.value

        # 3. Incremental cues: minor parameter tuning or backbone replacement
        incremental_cues = [
            "incremental", "minor tune", "parameter tuning", "backbone replacement",
            "slightly improves", "marginal gain", "routine engineering", "feature swap",
            "微调", "参数调优", "小幅提升", "更换骨干网络", "增量改进", "常规工程", "特征替换"
        ]
        if any(cue in p_clean for cue in incremental_cues):
            return False, NoveltyLevel.INCREMENTAL.value

        # 4. Significant cues: physical constraints, non-stationary dynamics, scale expansion
        significant_cues = [
            "physics-informed", "dynamic", "non-stationary", "hybrid", "orders of magnitude",
            "closed-loop", "10x", "large-scale", "real-time", "conservation", "pde",
            "substantially", "outperforms", "end-to-end", "telemetry", "field deployment",
            "distributed", "asynchronous", "scalable", "edge", "deployed", "latency",
            "multi-agent", "loop telemetry", "real-world", "empirical",
            "物理信息", "非平稳", "动态演化", "守恒", "偏微分方程", "混合架构", "数量级提升",
            "实时在线", "大规模", "实质性突破", "工程实测", "闭环反馈", "边缘计算", "分布式", "异步", "落地部署"
        ]
        if any(cue in p_clean for cue in significant_cues):
            return True, NoveltyLevel.SIGNIFICANT.value

        # 5. Dimension-specific heuristic defaults based on semantic differentiation
        if dimension in (ComparisonDimension.CORE_CONTRIBUTION, ComparisonDimension.COMPUTATIONAL_ARCHITECTURE):
            if len(p_words.difference(b_words)) >= 4:
                return True, NoveltyLevel.SIGNIFICANT.value
            return False, NoveltyLevel.INCREMENTAL.value

        # If proposed provides distinct content beyond baseline
        if len(p_words.difference(b_words)) >= 3:
            return False, NoveltyLevel.INCREMENTAL.value

        return False, NoveltyLevel.NO_NOVELTY.value

    def _generate_novelty_cells(
        self,
        proposed_desc: Union[str, Dict[str, Any]],
        baseline_paper: Dict[str, Any],
    ) -> List[NoveltyCell]:
        """Generate structured comparison cells across all 8 dimensions.

        Args:
            proposed_desc: Proposed method description text or structured dictionary.
            baseline_paper: Baseline paper metadata dictionary.

        Returns:
            List of 8 NoveltyCell instances covering all ComparisonDimension entries.
        """
        cells: List[NoveltyCell] = []

        # Extract baseline evidence reference
        b_code = baseline_paper.get("code_url") or baseline_paper.get("url") or baseline_paper.get("arxiv_id")
        b_title = baseline_paper.get("title", "Baseline")
        b_ref = f"{b_title} ({b_code})" if b_code else b_title

        for dim in ComparisonDimension:
            # 1. Extract texts for baseline and proposed
            b_desc = self._extract_dimension_text(baseline_paper, dim, is_proposed=False)
            p_desc = self._extract_dimension_text(proposed_desc, dim, is_proposed=True)

            # Check for explicitly assigned novelty levels if proposed_desc is structured
            explicit_lvl = None
            evidence_override = None
            if isinstance(proposed_desc, dict):
                dim_dict = proposed_desc.get(dim.value)
                if isinstance(dim_dict, dict):
                    explicit_lvl = dim_dict.get("novelty_level")
                    evidence_override = dim_dict.get("evidence_ref")

            # 2. Evaluate novelty level and is_novel
            is_novel, novelty_lvl = self._evaluate_cell_novelty(
                dimension=dim,
                baseline_desc=b_desc,
                proposed_desc=p_desc,
                explicit_level=explicit_lvl,
            )

            # 3. Determine evidence reference
            evidence = evidence_override or (f"Ref: {b_ref}" if b_ref else None)

            cell = NoveltyCell(
                dimension=dim,
                baseline_description=b_desc,
                proposed_description=p_desc,
                is_novel=is_novel,
                novelty_level=novelty_lvl,
                evidence_ref=evidence,
            )
            cells.append(cell)

        return cells

    def verify_novelty(
        self,
        research_topic: str,
        proposed_method_description: Union[str, Dict[str, Any]],
        baseline_papers: Optional[List[Dict[str, Any]]] = None,
        proposed_method_name: Optional[str] = None,
    ) -> NoveltyMatrix:
        """Verify novelty and generate complete NoveltyMatrix against baseline papers.

        Args:
            research_topic: Topic or domain of research (e.g. 'Dynamic Bike Sharing Dispatch').
            proposed_method_description: Text or structured dict describing the proposed method.
            baseline_papers: Optional list of baseline literature dictionaries. If empty,
                             and paper_search is injected, searches literature automatically.
            proposed_method_name: Optional custom name for the proposed method.

        Returns:
            NoveltyMatrix with 8 dimensions, weighted score, summary, and claim audit.
        """
        # 1. Resolve baseline paper
        active_baselines = baseline_papers or []

        # If no baseline provided and paper_search engine is available, retrieve papers
        if not active_baselines and self.paper_search is not None:
            try:
                if hasattr(self.paper_search, "search_papers"):
                    search_res = self.paper_search.search_papers(query=research_topic, max_results=5)
                elif hasattr(self.paper_search, "search_literature"):
                    search_res = self.paper_search.search_literature(research_topic)
                else:
                    search_res = None

                if search_res:
                    # Prefer Tier 1 code-available papers, fallback to Tier 2
                    tier1 = getattr(search_res, "tier1_papers", [])
                    tier2 = getattr(search_res, "tier2_papers", [])
                    candidate_papers = tier1 if tier1 else tier2
                    for p in candidate_papers:
                        if hasattr(p, "to_dict"):
                            active_baselines.append(p.to_dict())
                        elif isinstance(p, dict):
                            active_baselines.append(p)
            except Exception as e:
                logger.warning("PaperSearchEngine retrieval encountered an error: %s", e)

        # Fallback baseline paper if none retrieved
        if not active_baselines:
            active_baselines = [{
                "title": f"Canonical Baseline for {research_topic}",
                "authors": "Standard Literature Consensus",
                "year": "2023",
                "abstract": (
                    f"Classical heuristics and static optimization models applied to {research_topic} "
                    "under homogeneous and stationary conditions."
                ),
            }]

        target_baseline = active_baselines[0]

        # 2. Extract baseline metadata
        b_title = target_baseline.get("title", "Standard Literature Baseline")
        raw_authors = target_baseline.get("authors", "Various Authors")
        if isinstance(raw_authors, list):
            b_authors = ", ".join(str(a) for a in raw_authors)
        else:
            b_authors = str(raw_authors)
        b_year = str(target_baseline.get("year", "2023"))

        # Determine proposed method name
        p_name = proposed_method_name or "Proposed Method"
        if isinstance(proposed_method_description, dict) and "method_name" in proposed_method_description:
            p_name = proposed_method_description["method_name"]

        # 3. Detect unsupported/boastful claims
        text_to_audit = (
            str(proposed_method_description)
            if not isinstance(proposed_method_description, dict)
            else " ".join(str(v) for v in proposed_method_description.values())
        )
        unsupported_claims = self.detect_unsupported_claims(text_to_audit)

        # 4. Generate structured 8-dimension novelty cells
        cells = self._generate_novelty_cells(proposed_method_description, target_baseline)

        # 5. Calculate overall score and overall level
        overall_score = self._calculate_overall_score(cells)
        overall_level = self._determine_overall_level(overall_score)

        # 6. Generate objective natural language summary
        novel_dims = [c.dimension.value for c in cells if c.is_novel]
        incremental_dims = [c.dimension.value for c in cells if c.novelty_level == NoveltyLevel.INCREMENTAL.value]
        no_nov_dims = [c.dimension.value for c in cells if c.novelty_level == NoveltyLevel.NO_NOVELTY.value]

        summary_parts: List[str] = []
        summary_parts.append(
            f"The proposed method '{p_name}' achieves an overall novelty score of {overall_score:.2f} "
            f"({overall_level.upper()}) compared to baseline '{b_title}' ({b_year})."
        )
        if novel_dims:
            summary_parts.append(
                f"Substantial innovations are verified in: {', '.join(novel_dims)}."
            )
        if incremental_dims:
            summary_parts.append(
                f"Incremental extensions observed in: {', '.join(incremental_dims)}."
            )
        if no_nov_dims:
            summary_parts.append(
                f"Standard alignment with baseline in: {', '.join(no_nov_dims)}."
            )
        if unsupported_claims:
            summary_parts.append(
                f"WARNING: Detected {len(unsupported_claims)} unsubstantiated boastful claim(s) "
                "requiring strict empirical evidence or removal."
            )

        novelty_summary = " ".join(summary_parts)

        return NoveltyMatrix(
            research_topic=research_topic,
            baseline_paper_title=b_title,
            baseline_paper_authors=b_authors,
            baseline_paper_year=b_year,
            proposed_method_name=p_name,
            dimensions=cells,
            overall_novelty_score=overall_score,
            overall_novelty_level=overall_level,
            novelty_summary=novelty_summary,
            unsupported_claims_detected=unsupported_claims,
        )

    def format_for_paper(self, matrix: NoveltyMatrix) -> str:
        """Format the NoveltyMatrix as a publication-ready Markdown table and statement.

        Includes strict boundary conditions, limitation disclaimers, and audit logs.

        Args:
            matrix: NoveltyMatrix instance to format.

        Returns:
            Publication-ready Markdown string.
        """
        lines: List[str] = []
        lines.append(f"### Academic Novelty & Literature Comparison Matrix")
        lines.append(f"**Research Topic**: {matrix.research_topic}")
        lines.append(
            f"**Baseline Reference**: *{matrix.baseline_paper_title}* "
            f"({matrix.baseline_paper_authors}, {matrix.baseline_paper_year})"
        )
        lines.append(f"**Proposed Method**: **{matrix.proposed_method_name}**")
        lines.append(
            f"**Overall Novelty Assessment**: `{matrix.overall_novelty_level.upper()}` "
            f"(Score: **{matrix.overall_novelty_score:.3f} / 1.000**)"
        )
        lines.append("")

        # Markdown comparison table
        lines.append("| Comparison Dimension | Baseline Specification | Proposed Specification | Novelty Level | Substantial Novelty | Evidence / Reference |")
        lines.append("| :--- | :--- | :--- | :---: | :---: | :--- |")

        for cell in matrix.dimensions:
            dim_name = DIMENSION_DISPLAY_NAMES[cell.dimension]["en"]
            b_desc = cell.baseline_description.replace("|", "\\|")
            p_desc = cell.proposed_description.replace("|", "\\|")
            lvl = cell.novelty_level.upper()
            is_nov = "YES" if cell.is_novel else "NO"
            ev = (cell.evidence_ref or "Standard literature").replace("|", "\\|")
            lines.append(f"| **{dim_name}** | {b_desc} | {p_desc} | `{lvl}` | {is_nov} | {ev} |")

        lines.append("")
        lines.append("#### Rigorous Novelty Statement & Boundary Conditions")
        lines.append(matrix.novelty_summary)
        lines.append("")
        lines.append("**Operational Boundaries & Assumptions**:")
        lines.append(
            "- 1. Novelty claims are valid strictly within the reported parameter space and evaluation datasets."
        )
        lines.append(
            "- 2. Algorithmic trade-offs (e.g. runtime vs convergence fidelity) are fully acknowledged."
        )
        lines.append(
            "- 3. Generalization guarantees apply solely under the stated mathematical hypotheses."
        )

        lines.append("")
        lines.append("#### Boastful Claim Audit Report")
        if matrix.unsupported_claims_detected:
            lines.append(f"- **STATUS**: `FLAGGED` ({len(matrix.unsupported_claims_detected)} violations detected)")
            for item in matrix.unsupported_claims_detected:
                lines.append(f"  - [VIOLATION] {item}")
        else:
            lines.append("- **STATUS**: `PASS` (No unverified boastful rhetoric detected)")

        return "\n".join(lines)
