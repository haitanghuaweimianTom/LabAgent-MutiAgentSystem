"""Step output post-processors.

LLMs often include reasoning, thinking, and meta-commentary in their
responses. Before persisting or feeding into later steps, we extract the
actual content for each step type.
"""

from __future__ import annotations

import json
import re
from typing import Any

# Common LLM chatter patterns to strip
# Match the start of the response, eat up until we hit a paragraph break
# (blank line) or a structural marker.
_THINK_PREFIXES = [
    re.compile(r"^The user (?:is asking|wants|asked|has asked|provided).*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL),
    re.compile(r"^I (?:need|will|am going|have) to .*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL),
    re.compile(r"^Let me (?:think|try|write|draft|count|now|analyze|consider|design|start|begin|provide|outline).*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL),
    re.compile(r"^Sure[,!.].*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL),
    re.compile(r"^OK[,!.].*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL),
    re.compile(r"^Counting.*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL),
    re.compile(r"^Wait[,!.] the user.*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL),
]

# Lines that are mid-response thinking. Match at the start of a line.
_THINK_LINE_PATTERNS = [
    re.compile(r"^The user (?:wants|asked|is asking|has asked|provided).*?$", re.MULTILINE),
    re.compile(r"^I (?:need|will|am going|have) to .*?$", re.MULTILINE),
    re.compile(r"^Let me (?:think|try|write|draft|count|now|analyze|consider|design|start|begin|provide|outline|carefully|count|verify).*?$", re.MULTILINE),
    re.compile(r"^Sure[,!.].*?$", re.MULTILINE),
    re.compile(r"^OK[,!.].*?$", re.MULTILINE),
    re.compile(r"^Counting.*?$", re.MULTILINE),
    re.compile(r"^Wait[,!.].*?$", re.MULTILINE),
    re.compile(r"^Actually[,!.].*?$", re.MULTILINE),
    re.compile(r"^Key challenges? (?:addressed|include).*?(?=\n\n|\Z)", re.DOTALL | re.MULTILINE),
    re.compile(r"^Main results? from .*?(?=\n\n|\Z)", re.DOTALL | re.MULTILINE),
    re.compile(r"^Now[, ]+.*?$", re.MULTILINE),
    re.compile(r"^Now I (?:will|need to|can).*?$", re.MULTILINE),
    re.compile(r"^About \d+ characters?\..*?(?=\n|\Z)", re.MULTILINE),
    re.compile(r"^\(.*?characters? counting.*?\).*?$", re.MULTILINE),
    re.compile(r"^Let me (?:try|count) .*?characters?.*?(?=\n\n|\nCount|\Z)", re.DOTALL | re.MULTILINE),
    re.compile(r"^让我.*?(?=\n\n|```|\n【|\n#|\Z)", re.DOTALL | re.MULTILINE),
    re.compile(r"^The output .*?should .*?(?=\n\n|\Z)", re.DOTALL | re.MULTILINE),
    re.compile(r"^Here'?s? (?:a|an|the) .*?(?=\n\n|\Z)", re.DOTALL | re.MULTILINE),
    re.compile(r"^In summary.*?(?=\n\n|\Z)", re.DOTALL | re.MULTILINE),
    re.compile(r"^\*\*Background:\*\*$", re.MULTILINE),
    re.compile(r"^\*\*Total.*?$", re.MULTILINE),
    re.compile(r"^\*\*Existing methods.*?$", re.MULTILINE),
    re.compile(r"^Total.*?words.*?in Chinese.*?$", re.MULTILINE),
    re.compile(r"^\d+\. Problem background.*?$", re.MULTILINE),
    re.compile(r"^\d+\. Existing methods.*?$", re.MULTILINE),
    re.compile(r"^\d+\. Key challenges.*?$", re.MULTILINE),
    re.compile(r"^\d+\. Suggested approach path.*?$", re.MULTILINE),
]


def _strip_thinking(text: str) -> str:
    """Remove thinking paragraphs (best-effort heuristic).

    Strips:
    - Leading thinking paragraphs (anchored at start of text)
    - Mid-response thinking lines that begin with common LLM chatter
      openers like 'Let me', 'I need to', 'Wait,', 'About X characters'
    """
    for pat in _THINK_PREFIXES:
        text = pat.sub("", text, count=1).lstrip()
    for pat in _THINK_LINE_PATTERNS:
        text = pat.sub("", text).rstrip()
    return text.strip()


def _first_code_block(text: str) -> str | None:
    """Return the first ```python ... ``` (or ``` ... ```) block, or None."""
    m = re.search(r"```(?:python|py)?\n(.*?)```", text, re.DOTALL)
    if m:
        return m.group(0)
    return None


def _extract_chinese_sections(text: str) -> str:
    """Extract the Chinese-structured section between the markers we asked for.

    Strips thinking, then takes everything from the first 【 marker to the
    end (or to the last 【】 or *Keywords* / *关键词* line).
    """
    text = _strip_thinking(text)
    # Drop the "Let me count words" / "Revised" leading meta
    text = re.sub(
        r"^(Counting|Let me count|Total:).*?(?=\n【|\n#|\Z)",
        "", text, count=1, flags=re.DOTALL,
    ).lstrip()

    # Find the first 【 bracket marker
    m = re.search(r"【", text)
    if m:
        text = text[m.start():]
    # If we have Keywords: at the end, keep
    text = re.sub(r"\n\nKeywords:.*$", "", text, flags=re.DOTALL).rstrip() + "\n"
    return text.strip()


def _first_json_object(text: str) -> str | None:
    """Extract the first balanced JSON object from text."""
    text = _strip_thinking(text)
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    escape = False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return text[start : i + 1]
    return None


# --- Public API ---

def process_code(raw: str) -> dict[str, Any]:
    """Process code step output: extract first ```python``` block, strip thinking."""
    raw = _strip_thinking(raw)
    block = _first_code_block(raw)
    if block:
        return {
            "format": "code_block",
            "code": block,
            "raw": raw,
        }
    # No block found — return the raw text, prefixed with a note
    return {"format": "raw", "code": raw.strip(), "raw": raw}


def process_modeling(raw: str) -> dict[str, Any]:
    """Process modeling step output: extract first JSON object."""
    raw = _strip_thinking(raw)
    js = _first_json_object(raw)
    if js:
        try:
            parsed = json.loads(js)
            return {"format": "json", "data": parsed, "raw": raw, "json_text": js}
        except json.JSONDecodeError:
            pass
    return {"format": "raw", "data": None, "raw": raw, "json_text": None}


_SECTION_START_RE = re.compile(
    r"^\s*(?:#{1,6}\s"                                       # md headings
    r"|\*{1,3}[^*]{4,80}\*{1,3}\s*$"                          # standalone bold title
    r"|\d{1,2}\s*[.、，]\s*\S"
    r"|\d{1,2}\s+(?:引言|相关工作|方法|实现|实验|结果|讨论|结论"
    r"|Introduction|Related|Method|Approach|Experiment|Result"
    r"|Discussion|Conclusion|Implementation|Limitation))",
)


def _trim_abstract(text: str, max_chars: int = 1500) -> str:
    """Cut an abstract at the first paper-body boundary.

    Some models return a whole mini-paper (title + 摘要 + numbered sections)
    with no ``# Abstract`` heading; cut at the first structural boundary so
    only the true abstract survives, then fall back to the first paragraph if
    the text still exceeds ``max_chars``.
    """
    lines = (text or "").splitlines()
    kept: list[str] = []
    for i, ln in enumerate(lines):
        if i > 0 and _SECTION_START_RE.match(ln):
            break
        if re.match(r"^\s*(?:关键词|Keywords?)\s*[:：]", ln, re.IGNORECASE):
            break
        kept.append(ln)
    out = "\n".join(kept).strip()
    # Drop a meta opener such as "以下为您根据审稿意见重新撰写的…".
    if out.startswith(("以下为", "以下是")):
        idx = out.find("\n")
        out = out[idx + 1:].strip() if idx >= 0 else ""
    if len(out) > max_chars:
        first_para = re.split(r"\n\s*\n", out, maxsplit=1)[0]
        out = first_para.strip() or out[:max_chars]
    return out


def process_writing(raw: str) -> dict[str, Any]:
    """Process writing step output: extract Chinese sections."""
    # First strip thinking, then extract keywords from the still-intact
    # Chinese section (which includes the trailing Keywords: line).
    after_thinking = _strip_thinking(raw)

    keywords: list[str] = []
    for line in after_thinking.splitlines()[::-1]:
        if line.strip().lower().startswith(("keywords:", "关键词")):
            tail = line.split(":", 1)[-1] if ":" in line else line
            keywords = [k.strip() for k in re.split(r"[,;、\s]+", tail) if k.strip()]
            break

    # Now drop the Keywords line from the abstract.
    abstract = re.sub(r"\n\nKeywords:.*$", "", after_thinking, flags=re.DOTALL).rstrip() + "\n"
    # If the model returned a full paper (refine rewrites do), keep only the
    # abstract block so the assembler does not embed the whole paper.
    m = re.search(
        r"(?:^|\n)#{1,3}\s*\**Abstract\**\s*:?.*?\n(.*?)(?=\n#{1,3}\s|\Z)",
        abstract, re.DOTALL | re.IGNORECASE,
    )
    if m and m.group(1).strip():
        abstract = m.group(1).strip()
    else:
        # And keep the 【 ... 】 section
        abstract = _extract_chinese_sections(abstract) or abstract.strip()

    # Hard truncation: an abstract must never carry a nested paper body.
    abstract = _trim_abstract(abstract)

    return {
        "format": "structured",
        "abstract": abstract,
        "keywords": keywords,
        "raw": raw,
    }


def process_research(raw: str) -> dict[str, Any]:
    """Process research step output: strip thinking, return summary."""
    raw = _strip_thinking(raw)
    # Drop "The user wants me to ..." meta at the start
    return {"format": "summary", "text": raw.strip(), "raw": raw}


def process_review(raw: str) -> dict[str, Any]:
    """Process review step output: extract scores if present."""
    raw = _strip_thinking(raw)
    # Try to find scores like "novelty: 4/5"
    scores = {}
    for dim in ["novelty", "soundness", "clarity", "significance"]:
        m = re.search(rf"{dim}\s*[:=]?\s*(\d(?:\.\d)?)\s*/\s*5", raw, re.IGNORECASE)
        if m:
            scores[dim] = float(m.group(1))
    m = re.search(r"(accept|revise|reject)", raw, re.IGNORECASE)
    recommendation = m.group(1).lower() if m else None
    return {
        "format": "review",
        "text": raw.strip(),
        "scores": scores,
        "recommendation": recommendation,
        "raw": raw,
    }


def process_compile(raw: str) -> dict[str, Any]:
    """Process compile step: just strip thinking."""
    raw = _strip_thinking(raw)
    return {"format": "summary", "text": raw.strip(), "raw": raw}


_PROCESSORS = {
    "code": process_code,
    "modeling": process_modeling,
    "writing": process_writing,
    "research": process_research,
    "review": process_review,
    "compile": process_compile,
    "debate": process_research,
}


def process_step(step: str, raw: str) -> dict[str, Any]:
    """Dispatch to the right processor by step name."""
    fn = _PROCESSORS.get(step)
    if not fn:
        return {"format": "raw", "text": raw, "raw": raw}
    return fn(raw)
