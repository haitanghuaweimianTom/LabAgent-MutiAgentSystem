"""Paper search engine with open-source code detection and tier management."""

from src.tools.paper_search_engine import (
    ReferenceTier,
    PaperItem,
    LiteratureSearchResult,
    PaperSearchEngine,
    _detect_code_availability,
)
from src.tools.novelty_matrix import (
    ComparisonDimension,
    NoveltyLevel,
    NoveltyCell,
    NoveltyMatrix,
    NoveltyVerificationEngine,
    UNSUPPORTED_CLAIM_PATTERNS,
    DIMENSION_DISPLAY_NAMES,
    NOVELTY_LEVEL_SCORES,
    DIMENSION_WEIGHTS,
)
from src.tools.tectonic_compiler import (
    CompileStatus,
    CompileResult,
    TectonicCompiler,
)
from src.tools.context_guard import (
    safe_truncate_context,
    get_recommended_max_tokens,
    repair_truncated_json_or_markdown,
)

__all__ = [
    "ReferenceTier",
    "PaperItem",
    "LiteratureSearchResult",
    "PaperSearchEngine",
    "_detect_code_availability",
    "ComparisonDimension",
    "NoveltyLevel",
    "NoveltyCell",
    "NoveltyMatrix",
    "NoveltyVerificationEngine",
    "UNSUPPORTED_CLAIM_PATTERNS",
    "DIMENSION_DISPLAY_NAMES",
    "NOVELTY_LEVEL_SCORES",
    "DIMENSION_WEIGHTS",
    "CompileStatus",
    "CompileResult",
    "TectonicCompiler",
    "safe_truncate_context",
    "get_recommended_max_tokens",
    "repair_truncated_json_or_markdown",
]

