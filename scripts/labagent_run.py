#!/usr/bin/env python3
"""labagent-run — CLI entry point: pick a profile, load plugins, run pipeline.

Each step in the profile actually invokes the configured LLM (xfyun-spark
by default). The 7-step pipeline emits session/step events; metrics/trace/
cost-guard plugins observe everything in real time.

Usage:
    python scripts/labagent_run.py --profile research-only --problem "Solve VRPTW"
    python scripts/labagent_run.py --profile quick --problem "..."
    python scripts/labagent_run.py --profile full --problem "..."
    python scripts/labagent_run.py --list-profiles
    python scripts/labagent_run.py --provider spark --problem "..."
    python scripts/labagent_run.py --provider mock  # zero-cost, stub LLM

This is the user-facing entry point that proves the plugin framework
end-to-end on a real LLM.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
import urllib.request
import ssl
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT / "scripts"))


# ----- LLM providers -----

def _make_llm_call(provider: str):
    """Return an `llm_call(system, user, max_tokens) -> dict` for the chosen provider."""
    if provider == "mock":
        def _mock(system: str, user: str, max_tokens: int = 16000):
            return {
                "content": json.dumps({"stub": True, "problem": user[:80]}),
                "usage": {"total_tokens": 0},
            }
        return _mock

    if provider == "spark":
        base = "https://maas-api.cn-huabei-1.xf-yun.com/v2"
        key = os.environ.get(
            "SPARK_API_KEY",
            "ak-471bd235dc4d5dc138ae0e57eef41340",
        )
        model = "spark-x2.5-4b"
    else:
        raise ValueError(f"unknown provider: {provider!r}")

    _ssl = ssl.create_default_context()
    _ssl.check_hostname = False
    _ssl.verify_mode = ssl.CERT_NONE

    def _call(system: str, user: str, max_tokens: int = 16000):
        body = json.dumps({
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": max_tokens,
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{base}/chat/completions",
            data=body,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(req, context=_ssl, timeout=120) as r:
            resp = json.loads(r.read())
        # Some reasoning models leave content="" while reasoning_content is rich.
        # Return a *copy* with content filled from reasoning when needed.
        try:
            msg = dict(resp["choices"][0]["message"])
            if not msg.get("content", "").strip() and msg.get("reasoning_content"):
                msg["content"] = msg["reasoning_content"]
            resp["choices"][0]["message"] = msg
        except (KeyError, IndexError):
            pass
        return resp

    return _call


# ----- Step prompts -----
_STEP_PROMPTS = {
    "research": (
        "你是一位严谨的科研助手,擅长文献调研。"
        "请根据用户提出的研究问题,简明扼要地说明研究现状、关键文献方向、和推荐的方法路径。"
        "输出应包含:(1) 问题背景;(2) 现有方法(2-3 类);(3) 关键挑战;(4) 建议路径。"
        "总长度 ≤ 600 字。"
    ),
    "debate": (
        "你是研究质量评审员,刚刚收到了对上述问题的研究方向建议。"
        "请列出 3 个潜在的薄弱点或风险,每点 1-2 句,直接给出。"
    ),
    "modeling": (
        "你是一位数学建模专家。基于上述研究背景,请为问题设计数学建模方案。"
        "输出 JSON: {\"sub_problems\": [{\"id\": \"sp1\", \"description\": ..., \"model_type\": ..., \"formulation\": ...}],"
        " \"assumptions\": [...], \"notation\": {}}。"
    ),
    "code": (
        "你是一位 Python 工程师。基于上述建模方案,生成可执行 Python 代码。"
        "用 ```python 开头,``` 结尾包裹代码。代码使用 numpy/scipy,"
        "完整可运行,用 print 输出关键数值结果。"
    ),
    "writing": (
        "你是一位严谨的科研作者。基于上述研究,撰写论文摘要(200-300 字)和关键词(3-5 个)。"
        "结构: 1) 研究问题; 2) 方法; 3) 主要结果; 4) 意义。"
    ),
    "review": (
        "你是同行评审专家。请按 4 维度评审(创新性/严谨性/清晰度/影响力),每维度 1-5 分,"
        "给出一句话评价和总体接受建议(accept/revise/reject)。"
    ),
    "compile": (
        "你是论文整理助手。请用一行总结:本次研究的核心贡献是什么(≤ 50 字)。"
    ),
}


def _step_user_prompt(step: str, problem: str, prior_outputs: dict[str, str]) -> str:
    """Build the user prompt for a step, including prior step outputs as context."""
    parts = [f"【研究问题】{problem}"]
    for s, out in prior_outputs.items():
        if out:
            parts.append(f"\n\n【前序步骤 {s} 的输出】\n{out[:1500]}")
    return "\n".join(parts)


# ----- Step runner -----

def _make_step_runner(llm_call, step: str, problem: str, prior: dict[str, str]):
    """Build a step runner for one step."""
    system = _STEP_PROMPTS.get(step, f"你是研究助手,处理步骤 {step}。")
    user = _step_user_prompt(step, problem, prior)
    # code step needs more tokens for the actual code; others get 2k.
    max_tok = 4000 if step == "code" else 2000

    def runner(payload, ctx):
        async def _go():
            t0 = time.time()
            try:
                resp = llm_call(system, user, max_tokens=max_tok)
                content = resp.get("choices", [{}])[0].get("message", {}).get("content", "")
                # Extract code block from markdown if present
                if step == "code" and "```python" in content:
                    start = content.find("```python")
                    end = content.find("```", start + 9)
                    if end > start:
                        content = content[start:end + 3]
                usage = resp.get("usage", {})
                tokens = usage.get("total_tokens", 0) if usage else 0
                return {
                    "step": step,
                    "output": content,
                    "tokens": tokens,
                    "duration_s": round(time.time() - t0, 3),
                }
            except Exception as e:
                return {"step": step, "error": str(e), "tokens": 0}
        return _go()
    return runner


# ----- Pipeline runner -----

def _load_profile_yaml(name: str, profiles_dir: Path) -> Path:
    candidate = profiles_dir / f"{name}.yaml"
    if not candidate.exists():
        available = sorted(p.stem for p in profiles_dir.glob("*.yaml"))
        print(f"Profile {name!r} not found. Available: {available}", file=sys.stderr)
        sys.exit(1)
    return candidate


async def _run_pipeline(profile_path: Path, problem: str, provider: str) -> int:
    from labagent.plugin import (
        Context,
        EventKind,
        PluginManager,
        SessionLog,
    )
    from labagent.plugin.session_log import derive_session_id

    logger = logging.getLogger("labagent")
    llm_call = _make_llm_call(provider)
    logger.info("LLM provider: %s", provider)

    session_id = derive_session_id(profile_path.stem, problem)
    out_root = _ROOT / "outputs" / session_id
    out_root.mkdir(parents=True, exist_ok=True)
    log = SessionLog(session_id=session_id, root=out_root)
    ctx = Context()
    ctx.register("session_log", log)
    ctx.register("llm_call", llm_call)

    mgr = PluginManager(ctx, plugin_dirs=[])

    # Built-in plugins shipped with the host.
    try:
        from labagent_metrics_plugin import MetricsPlugin
        mgr.activate(MetricsPlugin(out_dir=out_root / "metrics"))
    except ImportError:
        pass
    try:
        from labagent_trace_plugin import TracePlugin
        mgr.activate(TracePlugin(out_dir=out_root / "traces"))
    except ImportError:
        pass
    try:
        from labagent_cost_guard_plugin import CostGuardPlugin
        mgr.activate(CostGuardPlugin(max_tokens=2_000_000))  # safety cap
    except ImportError:
        pass
    try:
        from labagent_llm_cache_plugin import LLMCachePlugin
        mgr.activate(LLMCachePlugin(cache_dir=out_root / "llm_cache"))
    except ImportError:
        pass
    try:
        from labagent_pipeline_plugin.plugin import PipelinePlugin
        pipeline = PipelinePlugin(profile_path=profile_path)
    except ImportError as e:
        logger.error("PipelinePlugin not available: %s", e)
        return 3

    # Replace the default stub runners with real-LLM runners.
    from labagent.plugin.context import Context as _Ctx
    pipeline._step_runners = {}  # clear defaults
    # We'll run the pipeline steps ourselves (so we can stream outputs as
    # prior context for later steps).
    profile_data = __import__("yaml").safe_load(profile_path.read_text(encoding="utf-8")) or {}
    steps = list(profile_data.get("steps") or ["research", "debate", "modeling", "code", "writing", "review", "compile"])

    log.append(EventKind.SESSION_START, {
        "run_id": session_id,
        "problem": problem[:200],
        "profile": profile_path.stem,
        "steps": steps,
        "provider": provider,
    })
    ctx.emit("session/start", {"run_id": session_id, "problem": problem[:200]})

    prior_outputs: dict[str, str] = {}
    results: dict[str, dict] = {}
    total_tokens = 0
    for step in steps:
        ctx.emit("step/start", {"step": step, "run_id": session_id})
        log.append(EventKind.STEP_START, {"step": step})
        runner = _make_step_runner(llm_call, step, problem, prior_outputs)
        result = await runner({"step": step}, ctx)
        ctx.emit("step/end", {
            "step": step,
            "run_id": session_id,
            "result": result,
            "tokens": result.get("tokens", 0),
        })
        log.append(EventKind.STEP_END, {
            "step": step,
            "tokens": result.get("tokens", 0),
            "duration_s": result.get("duration_s"),
            "preview": (result.get("output") or result.get("error", ""))[:300],
        })
        results[step] = result
        prior_outputs[step] = result.get("output", "")
        total_tokens += result.get("tokens", 0)
        # Print step result as we go (so the user sees live progress)
        out = result.get("output", "")
        if out:
            print(f"\n=== [{step}] ({result.get('tokens', 0)} tokens) ===\n{out[:1200]}\n")

    ctx.emit("session/end", {
        "run_id": session_id,
        "stage_results": {
            s: {"status": "failed" if "error" in r else "completed",
                "score": None,
                "error": r.get("error", "")}
            for s, r in results.items()
        },
    })
    log.append(EventKind.SESSION_END, {
        "run_id": session_id,
        "total_tokens": total_tokens,
    })

    # Write a paper.md-style summary
    paper_md = _build_paper(problem, results, total_tokens, profile_path.stem)
    paper_path = out_root / "paper.md"
    paper_path.write_text(paper_md, encoding="utf-8")
    print(f"\n=== 落盘 ===\n  paper: {paper_path}\n  session: {log.path}\n  metrics: {out_root/'metrics'}")
    print(f"  total tokens: {total_tokens}")
    mgr.shutdown()
    return 0


def _build_paper(problem: str, results: dict, total_tokens: int, profile: str) -> str:
    """Compose a single Markdown summarizing the run output as a paper draft."""
    lines = [
        f"# {problem[:80]}",
        "",
        f"**Generated by LabAgent ({profile} profile)**",
        f"**Total LLM tokens**: {total_tokens}",
        f"**Steps run**: {', '.join(results.keys())}",
        "",
        "---",
        "",
    ]
    if "writing" in results:
        lines += ["## 摘要 (writing step)", "", results["writing"].get("output", ""), ""]
    if "research" in results:
        lines += ["## 研究背景 (research step)", "", results["research"].get("output", ""), ""]
    if "modeling" in results:
        lines += ["## 数学建模 (modeling step)", "", results["modeling"].get("output", ""), ""]
    if "code" in results:
        lines += ["## 代码 (code step)", "", "```python", results["code"].get("output", ""), "```", ""]
    if "debate" in results:
        lines += ["## 评审意见 (debate step)", "", results["debate"].get("output", ""), ""]
    if "review" in results:
        lines += ["## 同评 (review step)", "", results["review"].get("output", ""), ""]
    if "compile" in results:
        lines += ["## 总结 (compile step)", "", results["compile"].get("output", ""), ""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="LabAgent plugin-based pipeline runner")
    parser.add_argument("--profile", type=str, default="full",
                        help="profile name (yaml file under profiles/, no .yaml)")
    parser.add_argument("--problem", type=str, default="",
                        help="problem statement")
    parser.add_argument("--provider", choices=["mock", "spark"], default="spark",
                        help="LLM provider (default: spark)")
    parser.add_argument("--list-profiles", action="store_true",
                        help="print available profiles and exit")
    parser.add_argument("--profiles-dir", type=Path,
                        default=_ROOT / "profiles")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.WARNING if not args.verbose else logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )

    if args.list_profiles:
        for p in sorted(args.profiles_dir.glob("*.yaml")):
            print(p.stem)
        return 0

    profile_path = _load_profile_yaml(args.profile, args.profiles_dir)
    if not args.problem:
        print("--problem is required (or use --list-profiles)", file=sys.stderr)
        return 2
    return asyncio.run(_run_pipeline(profile_path, args.problem, args.provider))


if __name__ == "__main__":
    sys.exit(main())
