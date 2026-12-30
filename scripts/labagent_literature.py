#!/usr/bin/env python3
"""LabAgent slash command: /literature — peer-literature analysis & idea mining.

Usage:
    python scripts/labagent_literature.py --topic "共享单车需求预测" \
        [--max-papers 12] [--out-dir outputs/literature]

Pipeline:
1. arXiv search (PaperSearchPlugin) for real, citable records;
2. LLM analysis per paper: method, limitations, *anomalies* (counter-intuitive
   results, contradictory findings across papers);
3. gap synthesis -> idea list, each idea with:
   - literature evidence (which papers/records support the gap),
   - verifiability (what experiment would falsify it, metric + baseline),
   - novelty statement (why it is not a repackaging).

Outputs: ideas.md (reviewable) + ideas.json (machine-readable).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for p in (str(_ROOT / "scripts"), str(_ROOT / "src")):
    if p not in sys.path:
        sys.path.insert(0, p)

sys.path.insert(0, str(_ROOT / "scripts"))
from labagent_run import _make_llm_call  # noqa: E402

ANALYST_SYSTEM_ZH = (
    "你是资深科研情报分析师。基于给定的真实论文记录(标题/摘要/年份),产出一份"
    "同行文献分析报告。要求:\n"
    "1. **逐篇速览**:每篇 1-2 句:核心方法 + 关键局限;\n"
    "2. **反常现象**:识别跨论文的矛盾结论、反直觉结果、被忽视的失败模式"
    "(没有就写'未发现',不得编造);\n"
    "3. **研究缺口**:2-4 条,每条标注证据来源(论文编号);\n"
    "4. **idea 清单**:3-5 个研究方向,每个 idea 必须包含:\n"
    "   - 文献依据:基于哪些论文的哪些缺口/反常现象(引用编号);\n"
    "   - 可验证性:验证实验设计(数据、基线、指标、预期可证伪结论);\n"
    "   - 创新点说明:为什么不是已有方法的重新包装。\n"
    "严格只使用提供的论文信息,不得虚构论文或数字。输出 Markdown。"
)

IDEAS_JSON_SYSTEM_ZH = (
    "你是科研选题顾问。把下方分析报告压缩为 JSON idea 清单,格式:\n"
    '{"ideas": [{"title": "...", "evidence": ["论文编号/现象"], '
    '"verifiability": {"data": "...", "baselines": "...", "metrics": "...", '
    '"falsifiable_prediction": "..."}, "novelty": "...", '
    '"venue_fit": "适合的会议/期刊与理由"}], '
    '"anomalies": ["..."], "gaps": ["..."]}\n'
    "严格只输出 JSON。只使用报告中的信息。"
)


async def run(topic: str, max_papers: int, out_dir: Path,
              provider: str = "auto") -> int:
    from labagent_paper_search import PaperSearchPlugin

    llm_call = _make_llm_call(provider)
    ps = PaperSearchPlugin(max_papers=max_papers)
    print(f"🔍 arXiv search: {topic} (max {max_papers} papers)...")
    _, literature = ps.search_with_papers(topic, language="zh")
    if not literature:
        print("error: arXiv search returned no papers", file=sys.stderr)
        return 1
    print(f"   retrieved {len(literature)} real records")

    # Compact the records for the analyst prompt.
    recs = []
    for i, p in enumerate(literature, 1):
        abstract = p.get("abstract") or p.get("summary") or ""
        recs.append(f"[{i}] {p.get('title', '')} ({str(p.get('published', ''))[:10]})\n"
                    f"abstract: {str(abstract)[:600]}")
    records_text = "\n\n".join(recs)

    print("🧠 analysing methods / limitations / anomalies...")
    report = llm_call(ANALYST_SYSTEM_ZH,
                      f"研究主题: {topic}\n\n真实论文记录:\n{records_text}",
                      max_tokens=4000)
    report_md = report.get("choices", [{}])[0].get("message", {}).get("content", "").strip()

    print("💡 extracting idea list...")
    ideas_raw = llm_call(IDEAS_JSON_SYSTEM_ZH, report_md, max_tokens=4000)
    ideas_text = ideas_raw.get("choices", [{}])[0].get("message", {}).get("content", "")
    ideas_json = None
    start = ideas_text.find("{")
    if start >= 0:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(ideas_text)):
            c = ideas_text[i]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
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
                        try:
                            ideas_json = json.loads(ideas_text[start:i + 1])
                        except json.JSONDecodeError:
                            ideas_json = None
                        break

    stamp = time.strftime("%Y%m%d-%H%M")
    slug = "".join(ch if ch.isalnum() else "-" for ch in topic)[:40].strip("-")
    out = out_dir / f"{stamp}-{slug}"
    out.mkdir(parents=True, exist_ok=True)
    (out / "papers.json").write_text(
        json.dumps(literature, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "ideas.md").write_text(
        f"# 同行文献分析 — {topic}\n\n"
        f"> 检索时间: {stamp} · 论文数: {len(literature)} · 全部为真实 arXiv 记录\n\n"
        f"{report_md}\n", encoding="utf-8")
    if ideas_json is not None:
        (out / "ideas.json").write_text(
            json.dumps(ideas_json, ensure_ascii=False, indent=2), encoding="utf-8")
        n = len(ideas_json.get("ideas") or [])
        print(f"   {n} ideas extracted")
    print(f"\n=== 落盘 ===\n  ideas: {out / 'ideas.md'}\n  papers: {out / 'papers.json'}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="/literature — peer-literature analysis & idea mining")
    ap.add_argument("--topic", required=True, help="research topic")
    ap.add_argument("--max-papers", type=int, default=12)
    ap.add_argument("--out-dir", default=str(_ROOT / "outputs" / "literature"))
    ap.add_argument("--provider", default="auto")
    args = ap.parse_args()
    return asyncio.run(run(args.topic, args.max_papers,
                           Path(args.out_dir), args.provider))


if __name__ == "__main__":
    sys.exit(main())
