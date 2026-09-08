"""labagent_paper_search - searches arxiv for relevant papers."""
from .plugin import PaperSearchPlugin, _search_arxiv, build_literature_block, _extract_search_terms
__all__ = ["PaperSearchPlugin", "_search_arxiv", "build_literature_block", "_extract_search_terms"]
