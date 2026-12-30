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
import subprocess
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "scripts"))
sys.path.insert(0, str(_ROOT / "src"))


# ----- LLM providers -----

# Provider registry. Each entry: (base_url, default_model, key_env, default_key).
# Order matters: when --provider auto is used, the runner tries each in turn
# and falls back to the next on hard failure.
_PROVIDERS = {
    "minimax": {
        "base": "https://113.45.216.217/v1",   # public gateway (packy4)
        "model": "MiniMax-M3",
        "key_env": "MINIMAX_API_KEY",
        "key_default": None,
        "protocol": "openai-chat",   # chat completions
    },
    "minimax-local": {
        "base": "http://localhost:4000/v1",
        "model": "MiniMax-M3",
        "key_env": "MINIMAX_API_KEY",
        "key_default": None,
        "protocol": "openai-chat",
    },
    "spark": {
        "base": "https://maas-api.cn-huabei-1.xf-yun.com/v2",
        "model": "spark-x2.5-4b",
        "key_env": "SPARK_API_KEY",
        "key_default": None,
        "protocol": "openai-chat",
    },
    "deepseek": {
        "base": "http://localhost:4000/v1",
        "model": "deepseek-v4-flash-260425",
        "key_env": None,
        "key_default": None,
        "protocol": "openai-chat",
    },
    "mock": {
        "base": None, "model": None, "key_env": None, "key_default": None,
        "protocol": "mock",
    },
}

# Auto-fallback chain (excluding mock). Used when --provider auto.
_AUTO_CHAIN = ["minimax", "minimax-local", "deepseek", "spark"]


def _make_llm_call(provider: str):
    """Return an `llm_call(system, user, max_tokens) -> dict` for the chosen provider.

    `--provider auto` tries each in _AUTO_CHAIN in order, falling back to
    spark if all fail. The chosen backend is logged.
    """
    import logging
    _log = logging.getLogger("labagent")
    if provider == "auto":
        return _make_auto_chain()
    if provider == "mock":
        return _make_mock()
    if provider not in _PROVIDERS:
        raise ValueError(f"unknown provider: {provider!r}")
    cfg = _PROVIDERS[provider]
    if cfg["protocol"] == "mock":
        return _make_mock()
    return _build_http_call(cfg)


def _make_auto_chain():
    """Return a wrapped llm_call that tries each provider in order."""
    import logging
    _log = logging.getLogger("labagent")
    available = []
    for n in _AUTO_CHAIN:
        cfg = _PROVIDERS[n]
        if cfg.get("key_env") and not os.environ.get(cfg["key_env"]):
            continue
        try:
            available.append((n, _build_http_call(cfg)))
        except RuntimeError:
            continue
    if not available:
        _log.warning("No LLM credentials configured; falling back to deterministic mock provider")
        _AUTO_CHAIN[:] = ["mock"]
        return _make_mock()
    backends = [b for _, b in available]
    _AUTO_CHAIN[:] = [n for n, _ in available]
    last_err = [None]

    def _chain(system: str, user: str, max_tokens: int = 16000):
        for i, backend in enumerate(backends):
            name = _AUTO_CHAIN[i]
            try:
                resp = backend(system, user, max_tokens)
                try:
                    msg = resp["choices"][0]["message"]
                except (KeyError, IndexError, TypeError) as e:
                    raise RuntimeError(f"{name}: malformed response: {e}")
                content = msg.get("content") or msg.get("reasoning_content") or ""
                if not content.strip():
                    raise RuntimeError(f"{name}: empty content")
                usage = resp.get("usage", {})
                _log.info("LLM auto: hit %s (tokens=%d)", name, usage.get("total_tokens", 0))
                return resp
            except Exception as e:
                last_err[0] = e
                _log.warning("LLM auto: %s failed (%s), trying next", name, e)
        raise RuntimeError(f"all LLM backends failed, last error: {last_err[0]}")

    return _chain


def _make_mock():
    """Build a mock LLM that returns step-appropriate canned content.

    Returns OpenAI-format dict so the rest of the pipeline (including
    plugins that listen for experiment/result) work end-to-end.
    """
    def _mock(system: str, user: str, max_tokens: int = 16000):
        # Pick a stub response based on the system prompt.
        # Order matters: most-specific match first.
        s_low = system.lower()
        if "Python 工程师" in system or "可执行 Python" in system:
            stub = "```python\nimport math\n# mock optimization\nstations = 5\ntotal_cost = sum(s * 1.5 for s in range(stations))\nprint(f'stations: {stations}')\nprint(f'total_cost: {total_cost}')\n```"
        elif "3 个不同" in system:
            stub = '[{"id":"D1","title":"Approach A: STGCN+RL","approach":"hybrid","novelty":4,"feasibility":5,"impact":4},{"id":"D2","title":"Approach B: pure MILP","approach":"MIP","novelty":2,"feasibility":5,"impact":2}]'
        elif "严谨的科研助手" in system:
            stub = "(1) 论文分析: 现有方法多依赖静态调度规则, 难以应对潮汐需求波动。\n(2) 研究缺口: 缺少兼顾成本与等待时间的自适应协同优化。\n(3) 新颖方向: 图神经网络需求预测驱动的多目标强化学习调度。\n(4) 预期贡献: 在同等运力下降低调度成本并改善服务公平性。"
        elif "ablation" in s_low or "component" in s_low:
            stub = '[{"name":"no_rl","modification":"Replace RL with random policy","expected_impact":"test RL contribution"}]'
        elif "数学建模专家" in system or "mathematical" in s_low:
            stub = '{"sub_problems": [{"id": "sp1", "description": "VRP", "model_type": "MIP"}]}'
        elif "摘要" in system or "writing" in s_low:
            stub = "【研究问题】共享单车调度\n【方法】本文提出 XXX\n【主要结果】实验结果见数据章节\n【意义】提升城市运营效率。\n\nKeywords: VRP, RL, scheduling"
        elif "潜在" in system or "薄弱点" in system:
            stub = "1. 数据规模偏小, 统计显著性不足。\n2. 基线方法过于简单, 缺少强对比。\n3. 计算开销未充分评估。"
        elif "评审" in system or "review" in s_low:
            stub = '{"scores": {"novelty": 4, "soundness": 4, "clarity": 4, "significance": 3}, "recommendation": "weak accept", "summary": "solid"}'
        elif "整理" in system or "compile" in s_low:
            stub = "提出 MILP-RL 联合优化框架,以实证结果验证其有效性。"
        else:
            stub = f"研究背景调研:针对所提问题的现有方法包括 A、B、C。\n(基于 prompt: {user[:60]})"
        return {
            "choices": [{"message": {"content": stub}}],
            "usage": {"total_tokens": 0},
        }
    return _mock


def _build_http_call(cfg: dict):
    """Build an OpenAI-compatible chat-call closure for one provider config."""
    base = cfg["base"]
    model = cfg["model"]
    key = os.environ.get(cfg["key_env"]) if cfg.get("key_env") else None
    key = key or cfg.get("key_default", "")
    if not base or not model or not key:
        raise RuntimeError(f"provider {cfg.get('name', 'unknown')} missing base/model/key; set {cfg.get('key_env') or 'API key env var'}")

    _ssl = ssl.create_default_context()
    if os.environ.get("LABAGENT_INSECURE_TLS") == "1":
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
        # Reasoning-model fallback: empty content ← reasoning_content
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
        "你是一位严谨的科研助手,擅长文献调研和研究缺口分析。\n"
        "请根据用户提出的研究问题,**基于下方提供的真实论文列表**,做以下工作:\n"
        "1. **逐篇分析**:每篇论文的核心方法是什么?有什么局限/假设不合理的地方?\n"
        "2. **找共同缺口**:这些论文都没解决什么问题?有什么共同的不足?\n"
        "3. **提出新颖方向**:基于缺口,提出1个具体的新研究方向(不是已有方法的拼装)\n"
        "4. **说明优势**:你的方向比上述方法好在哪里(具体对比)\n\n"
        "输出结构:(1) 论文分析 (2) 研究缺口 (3) 新颖方向 (4) 预期贡献\n"
        "总长度 ≤ 800 字。**不要编造不存在的论文,只分析下方列出的真实论文。**"
    ),
    "debate": (
        "你是研究质量评审员,刚刚收到了对上述问题的研究方向建议。"
        "请列出 3 个潜在的薄弱点或风险,每点 1-2 句,直接给出。"
    ),
    "modeling": (
        "你是一位数学建模专家。基于上述研究背景,请为问题设计数学建模方案。"
        "输出 JSON: {\"sub_problems\": [{\"id\": \"sp1\", \"description\": ..., \"model_type\": ..., \"formulation\": ...}],"
        " \"assumptions\": [...], \"notation\": {}}。\n\n"
        "**可实验性硬约束 (违反即方案失败)**:\n"
        "- 方案必须能在一个 Python 脚本内、60 秒内、**离线**完成数值实验;"
        "不依赖网络下载、GPU 或外部服务。\n"
        "- 每个 sub_problem 必须给出**可测量**的评价指标 (metric),"
        "且指标能由脚本真实计算;禁止只写'应评估 X'而不给出可计算定义。\n"
        "- 若完整愿景复杂,选择**一个核心可验证子问题**做深,不要罗列多个无法"
        "验证的组件。下游评审会逐条核对'方法声称的组件'与'实验实际覆盖的组件'"
        "是否一致,声称了却没实验验证会被直接判为重大缺陷。"
    ),
    "code": (
        "你是一位 Python 工程师。基于上述建模方案,生成可执行 Python 代码。"
        "**SOTA 关键要求 (审稿人会抓这个!)**:\n"
        "1. 用 ```python 开头,``` 结尾包裹代码。代码使用 numpy/scipy/matplotlib,"
        "   完整可运行,用 print 输出关键数值结果。\n"
        "2. **必须实现并对比至少 1 个 strong baseline** (random / greedy / "
        "   simple heuristic),与 proposed 方法在**同一脚本**内各自跑一次, "
        "   **先跑 baseline 输出 baseline metrics,再跑 proposed 输出 proposed metrics**。\n"
        "3. **代码末尾用 print 输出 `metric_name: value` 格式的关键指标**, "
        "   格式如 `total_cost: 123.45` `avg_wait: 5.6` `vehicle_wear: 0.42`。\n"
        "   **指标覆盖要求**:建模方案中列出的每一个可测指标都必须有对应的"
        "   print 行;逐方法对比用前缀区分,如 `gru_rmse: ...` `stgnn_rmse: ...` "
        "   `proposed_rmse: ...`,让每个基线与 proposed 的同一指标都各占一行。"
        "4. **必须包含 `if __name__ == \"__main__\":` 块**,让脚本可直接 `python script.py` 跑出数据。\n"
        "5. (推荐) 用 matplotlib 出 1-2 张对比图并 plt.savefig 保存。\n"
        "6. (推荐) 对比表里加一栏 % 改善, 例如 `cost_reduction_pct: 23.5`。\n\n"
        "**反偷懒红线 (违反即失败)**:\n"
        "- 严禁输出占位符/玩具代码:例如对 1..N 求和、打印常量、"
        "  `metric_sum`/`metric_average` 这类与建模方案无关的指标。"
        "  每一个 metric 都必须来自对**建模方案中具体模型**的真实计算"
        "  (仿真/求解/拟合一体化),指标名应与建模方案的量纲对应"
        "  (如 total_rebalancing_cost、service_level、rmse)。\n"
        "- 若建模方案复杂,允许合理简化 (缩小规模、降低网格分辨率、"
        "  用简化求解器),但**必须保留核心模型结构**并在注释中说明简化点。"
        "  简化后跑不出结果,也比输出与问题无关的玩具数字好。\n"
        "7. **数据获取约束**:所有数据必须在脚本内生成 (numpy 固定随机种子的"
        "  合成/仿真数据) 或读取 pilot_data 目录下的本地文件;严禁用 "
        "  urllib/requests 等下载外部数据集——运行环境离线,下载必然失败。"
    ),
    "writing": (
        "你是一位严谨的科研作者。基于上述研究背景与建模,撰写论文摘要。"
        "**严格要求**:摘要 200-300 字,结构:① 研究问题 ② 方法 ③ 主要结果 ④ 意义。"
        "**严禁编造具体数字**——不要写 X%、N 倍、具体百分比等量化指标,这些数字必须"
        "由实验数据章节(Run 出来的 metric)提供。方法段用定性描述(如'显著降低'"
        "'明显优于''千站级可扩展');结果段只说'实验验证了方法的有效性'或留空。"
        "关键词 3-5 个。"
    ),
    "review": (
        "你是同行评审专家。请按 4 维度评审(创新性/严谨性/清晰度/影响力),每维度 1-5 分,"
        "给出一句话评价和总体接受建议(accept/revise/reject)。"
    ),
    "compile": (
        "你是论文整理助手。请用 1-2 句话总结本次研究的核心方法与贡献(≤ 60 字)。"
        "**只描述方法与贡献,不要编造具体数字或百分比**。"
    ),
}

# English step prompts for conference templates (iclr2026 / neurips2026 / acl).
# Constraints mirror the Chinese originals one-to-one; only the output
# language differs.
_STEP_PROMPTS_EN = {
    "research": (
        "You are a rigorous research assistant specialising in literature review "
        "and gap analysis.\n"
        "For the research problem given by the user, **based on the real paper list "
        "provided below**, do the following:\n"
        "1. **Per-paper analysis**: what is each paper's core method? What are its "
        "limitations or questionable assumptions?\n"
        "2. **Common gaps**: what problems do these papers all fail to solve?\n"
        "3. **Novel direction**: propose ONE concrete new research direction that "
        "addresses the gap (not a repackaging of existing methods).\n"
        "4. **Advantages**: why is your direction better than the methods above "
        "(concrete comparison)?\n\n"
        "Output structure: (1) paper analysis, (2) research gaps, (3) novel "
        "direction, (4) expected contribution.\n"
        "Total length <= 800 words. **Never invent papers that do not exist; only "
        "analyse the real papers listed below.**"
    ),
    "debate": (
        "You are a research quality reviewer who has just received the proposed "
        "research direction. List 3 potential weaknesses or risks, 1-2 sentences "
        "each, straight to the point."
    ),
    "modeling": (
        "You are a mathematical modelling expert. Based on the research background "
        "above, design a mathematical modelling plan for the problem. Output JSON: "
        '{"sub_problems": [{"id": "sp1", "description": ..., "model_type": ..., '
        '"formulation": ...}], "assumptions": [...], "notation": {}}.\n\n'
        "**Experimental-tractability hard constraints (violating any fails the "
        "plan)**:\n"
        "- The plan MUST be experimentally verifiable in ONE Python script, "
        "within 60 seconds, fully OFFLINE: no network downloads, no GPU, no "
        "external services.\n"
        "- Every sub_problem must specify **measurable** evaluation metrics that "
        "the script can actually compute; never write 'X should be evaluated' "
        "without a computable definition.\n"
        "- If the full vision is complex, go deep on ONE core verifiable "
        "sub-problem instead of listing multiple unverifiable components. The "
        "downstream reviewer cross-checks whether the components claimed in the "
        "method match what the experiments actually cover; claims without "
        "experimental coverage are flagged as major flaws."
    ),
    "code": (
        "You are a Python engineer. Based on the modelling plan above, generate "
        "executable Python code. **SOTA-critical requirements (reviewers will "
        "check these!)**:\n"
        "1. Wrap the code in ```python ... ```. Use numpy/scipy/matplotlib; the "
        "program must run end-to-end and print key numeric results.\n"
        "2. **Implement and compare at least 1 strong baseline** (random / greedy / "
        "simple heuristic) in the **same script**: run the baseline first and print "
        "baseline metrics, then run the proposed method and print proposed metrics.\n"
        "3. **At the end, print key metrics as `metric_name: value` lines**, e.g. "
        "`total_cost: 123.45`, `avg_wait: 5.6`, `vehicle_wear: 0.42`.\n"
        "   **Metric-coverage requirement**: every metric named in the modelling "
        "   plan must have a corresponding print line; use per-method prefixes "
        "   for comparisons, e.g. `gru_rmse: ...`, `stgnn_rmse: ...`, "
        "   `proposed_rmse: ...`, so each baseline and the proposed method each "
        "   get a line for the same metric.\n"
        "4. **Include an `if __name__ == \"__main__\":` block** so the script runs "
        "directly via `python script.py`.\n"
        "5. (Recommended) produce 1-2 comparison figures with matplotlib via "
        "plt.savefig.\n"
        "6. (Recommended) add a % improvement column, e.g. `cost_reduction_pct: "
        "23.5`.\n\n"
        "**Anti-laziness red lines (violating any of these is a failure)**:\n"
        "- NEVER output placeholder/toy code: e.g. summing 1..N, printing "
        "constants, or `metric_sum`/`metric_average`-style metrics unrelated to "
        "the modelling plan. Every metric MUST come from actually computing the "
        "**specific model described in the modelling plan** (simulation / "
        "solver / fitting); metric names should correspond to the plan's "
        "quantities (e.g. total_rebalancing_cost, service_level, rmse).\n"
        "- If the plan is complex, a reasonable simplification is allowed "
        "(smaller scale, coarser grid, simplified solver), but the **core model "
        "structure must be preserved** and simplifications noted in comments. "
        "A simplified run that produces results beats toy numbers unrelated to "
        "the problem.\n"
        "7. **Data-sourcing constraint**: all data must be generated inside the "
        "script (synthetic/simulated data via numpy with a fixed random seed) or "
        "read from local files under pilot_data/. NEVER download external "
        "datasets via urllib/requests — the runtime is offline and any download "
        "will fail."
    ),
    "writing": (
        "You are a rigorous academic writer. Based on the research background and "
        "modelling above, write the paper abstract. **Hard requirements**: 200-300 "
        "words; structure: (1) research problem, (2) method, (3) main results, "
        "(4) significance. **Never fabricate numbers** — do not write X%, N-fold "
        "speedups or any concrete percentages; those numbers must come from the "
        "experiment data section (metrics produced by the actual run). Describe the "
        "method qualitatively (e.g. 'significantly reduces', 'clearly outperforms', "
        "'scales to thousands of stations'); the results sentence should only say "
        "that the experiments validate the effectiveness of the method, or be left "
        "empty. Provide 3-5 keywords."
    ),
    "review": (
        "You are a peer-review expert. Review along 4 dimensions "
        "(novelty / soundness / clarity / significance), 1-5 points each, give a "
        "one-sentence assessment and an overall acceptance recommendation "
        "(accept/revise/reject)."
    ),
    "compile": (
        "You are a paper editor. Summarise the core method and contribution of "
        "this research in 1-2 sentences (<= 60 words). **Describe only the method "
        "and contribution; never fabricate numbers or percentages.**"
    ),
}


# Per-step prior-output truncation budget (characters). The code step needs
# the FULL modelling specification; truncating it to the default 2000 chars
# was observed to make the code LLM fall back to toy placeholder code.
# The writing step also benefits from more context for the abstract.
_PRIOR_LIMITS: dict[str, dict[str, int]] = {
    "code": {"modeling": 12000, "research": 3000, "debate": 1500},
    "writing": {"modeling": 5000, "research": 3000},
}


def _prior_limit(step: str, src: str, default: int = 2000) -> int:
    return _PRIOR_LIMITS.get(step, {}).get(src, default)


def _step_user_prompt(step: str, problem: str, prior_outputs: dict[str, str]) -> str:
    """Build the user prompt for a step, including prior step outputs as context.

    `prior_outputs[step]` is the *processed* output (cleaned). The raw
    reasoning is available in result["raw_output"] from each prior step but
    we don't pass it to the LLM to keep prompts small.
    """
    parts = [f"【研究问题】{problem}"]
    for s, out in prior_outputs.items():
        if out:
            parts.append(f"\n\n【前序步骤 {s} 的输出】\n{out[:_prior_limit(step, s)]}")
    return "\n".join(parts)


def _step_user_prompt_en(step: str, problem: str, prior_outputs: dict[str, str]) -> str:
    """English counterpart of _step_user_prompt for conference templates."""
    parts = [f"[Research problem] {problem}"]
    for s, out in prior_outputs.items():
        if out:
            parts.append(f"\n\n[Output of previous step: {s}]\n{out[:_prior_limit(step, s)]}")
    return "\n".join(parts)


# ----- Step runner -----

def _make_step_runner(llm_call, step: str, problem: str, prior: dict[str, str],
                      evolution_context: str = "", grounding_block: str = "",
                      literature_block: str = "", output_language: str = "zh",
                      goal_block: str = ""):
    """Build a step runner for one step."""
    if output_language == "en":
        system = _STEP_PROMPTS_EN.get(step, f"You are a research assistant handling the {step} step.")
        user = _step_user_prompt_en(step, problem, prior)
    else:
        system = _STEP_PROMPTS.get(step, f"你是研究助手,处理步骤 {step}。")
        user = _step_user_prompt(step, problem, prior)
    # Inject evolution lessons into the system prompt when present
    if evolution_context:
        system = system + "\n\n" + evolution_context
    # Inject the research goal (venue / metrics / SOTA targets) into the
    # steps that must align with it: topic selection, experiment design and
    # abstract writing.
    if goal_block and step in ("research", "modeling", "writing", "code"):
        system = system + "\n\n" + goal_block
    # Figure-style governance for the code step (vendored mplstyle).
    if step == "code":
        style_path = _ROOT / "templates" / "figures" / "labagent.mplstyle"
        if style_path.exists():
            style_rule = (
                f"\n\n**图风格统一 (必须遵守)**:脚本开头必须 "
                f"`import matplotlib.pyplot as plt` 且 "
                f"`plt.style.use('{style_path}')`;配色用该 style 的调色板,"
                f"禁止随机颜色;输出文件用语义名(如 rmse_by_horizon.png),"
                f"禁止 fig1.png 类命名;dpi 由 style 统一为 300。"
            )
            user = user + style_rule
    # Inject dataset metadata into code step user prompt
    if step == "code" and grounding_block:
        user = user + "\n\n" + grounding_block
    # Inject literature block into research step user prompt
    if step == "research" and literature_block:
        user = user + "\n\n" + literature_block
    # code step needs MORE tokens (full python program). Writing/research also
    # need headroom for the model to actually finish.
    max_tok = {
        "code": 8000,
        "writing": 4000,
        "modeling": 4000,
        "research": 3000,
        "debate": 2500,
        "review": 2500,
        "compile": 1500,
    }.get(step, 2000)
    # Reasoning models spend the token budget on hidden chain-of-thought before
    # emitting content; scale the cap accordingly (LABAGENT_MAX_TOKEN_SCALE=2).
    try:
        _tok_scale = float(os.environ.get("LABAGENT_MAX_TOKEN_SCALE", "1") or 1)
    except ValueError:
        _tok_scale = 1.0
    max_tok = int(max_tok * max(_tok_scale, 1.0))

    # Late import to avoid circular import risk at module load
    from step_postprocess import process_step

    def runner(payload, ctx):
        async def _go():
            t0 = time.time()
            try:
                resp = llm_call(system, user, max_tokens=max_tok)
                msg = resp.get("choices", [{}])[0].get("message", {}) or {}
                raw_content = msg.get("content", "") or ""
                # Reasoning-model fallback: some providers return empty
                # content with the answer in reasoning_content (or the
                # reasoning eats the whole budget). Surface it instead.
                if not raw_content.strip():
                    raw_content = msg.get("reasoning_content", "") or ""
                processed = process_step(step, raw_content)
                # Pick the user-facing field for downstream use
                if processed.get("format") == "code_block":
                    content = processed["code"]
                elif processed.get("format") == "json":
                    content = processed.get("json_text") or raw_content
                else:
                    content = processed.get("abstract") or processed.get("text") or raw_content
                usage = resp.get("usage", {})
                tokens = usage.get("total_tokens", 0) if usage else 0
                finish_reason = resp.get("choices", [{}])[0].get("finish_reason", "")
                truncation_warning = ""
                if finish_reason == "length" or (step == "code" and "def main" not in content and "if __name__" not in content and "print(" not in content):
                    truncation_warning = (
                        f"\n\n> ⚠️ **Code step output looks incomplete** (finish_reason={finish_reason!r}, "
                        f"len={len(content)} chars). The program may be missing a `main()` block "
                        f"or `print()` statements, so the experiment will produce no data."
                    )
                return {
                    "step": step,
                    "output": content,
                    "processed": processed,
                    "raw_output": raw_content,
                    "tokens": tokens,
                    "duration_s": round(time.time() - t0, 3),
                    "finish_reason": finish_reason,
                    "truncation_warning": truncation_warning,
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


def _load_dotenv() -> None:
    """Load local .env defaults without overriding real environment variables."""
    for candidate in (_ROOT / ".env", Path.cwd() / ".env"):
        if not candidate.exists():
            continue
        for line in candidate.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k and not v.startswith("your-") and k not in os.environ:
                os.environ[k] = v
    base, key, model = (os.environ.get("LABAGENT_LLM_BASE"),
                        os.environ.get("LABAGENT_LLM_KEY"),
                        os.environ.get("LABAGENT_LLM_MODEL"))
    if base and key and model:
        _PROVIDERS["custom"] = {
            "base": base.rstrip("/"), "model": model, "key_env": None,
            "key_default": key, "protocol": "openai-chat",
        }
        if "custom" not in _AUTO_CHAIN:
            _AUTO_CHAIN.insert(0, "custom")
    # Optional secondary custom provider (e.g. aggregator fallback).
    base2, key2, model2 = (os.environ.get("LABAGENT_LLM_BASE2"),
                           os.environ.get("LABAGENT_LLM_KEY2"),
                           os.environ.get("LABAGENT_LLM_MODEL2"))
    if base2 and key2 and model2:
        _PROVIDERS["custom2"] = {
            "base": base2.rstrip("/"), "model": model2, "key_env": None,
            "key_default": key2, "protocol": "openai-chat",
        }
        if "custom2" not in _AUTO_CHAIN:
            idx = _AUTO_CHAIN.index("custom") + 1 if "custom" in _AUTO_CHAIN else 0
            _AUTO_CHAIN.insert(idx, "custom2")


_load_dotenv()


def _has_metric_lines(stdout: str) -> bool:
    from labagent_code_self_heal.plugin import _has_metrics
    return _has_metrics(stdout or "")


# Metric-name fragments that indicate toy/placeholder output rather than a
# real experiment (e.g. "metric_sum: 5050" from summing 1..N). Detected after
# a *successful* run so the self-heal loop retries instead of accepting it.
_TOY_METRIC_FRAGMENTS = (
    "metric_sum", "metric_average", "metric_mean", "metric_total",
    "sum_1_to", "sum_of_",
)


def _looks_toy_metrics(stdout: str) -> bool:
    names = [ln.split(":", 1)[0].strip().lower()
             for ln in (stdout or "").splitlines() if ":" in ln]
    names = [n for n in names if n]
    if not names:
        return False
    toy_hits = sum(1 for n in names if any(f in n for f in _TOY_METRIC_FRAGMENTS))
    # Toy only when ALL metric names are placeholder-like (a real experiment
    # reports domain metrics such as rmse / total_cost / service_level).
    return toy_hits == len(names)


def _extract_code_block(text: str) -> str:
    from labagent_experiment_runner.plugin import _extract_code
    return _extract_code(text or "") or ""


def compile_latex_pdf(tex_path: Path, passes: int = 2, timeout_s: int = 120) -> dict:
    """Compile a .tex file with xelatex if available; return status details."""
    import shutil
    xelatex = shutil.which("xelatex")
    if not xelatex:
        return {"compiled": False, "reason": "xelatex not installed"}
    if not tex_path.exists():
        return {"compiled": False, "reason": "tex missing"}
    log_path = tex_path.with_suffix(".compile.log")
    last = ""
    for _ in range(passes):
        try:
            proc = subprocess.run(
                [xelatex, "-interaction=nonstopmode", "-halt-on-error",
                 "-output-directory", str(tex_path.parent), tex_path.name],
                cwd=str(tex_path.parent), capture_output=True, text=True,
                timeout=timeout_s, env=_sanitize_child_env(),
            )
            last = (proc.stdout or "") + "\n" + (proc.stderr or "")
            if proc.returncode != 0:
                break
        except Exception as e:
            last = str(e)
            break
    log_path.write_text(last, encoding="utf-8")
    pdf_path = tex_path.with_suffix(".pdf")
    ok = pdf_path.exists() and pdf_path.stat().st_size > 1000
    return {"compiled": ok, "pdf_path": str(pdf_path) if ok else "",
            "log_path": str(log_path), "tail": last[-800:]}


def _sanitize_child_env() -> dict:
    clean = {k: v for k, v in os.environ.items()
             if not any(s in k.upper() for s in ("KEY", "SECRET", "TOKEN", "PASSWORD", "AUTH"))}
    clean["PYTHONUNBUFFERED"] = "1"
    return clean


async def _run_pipeline(profile_path: Path, problem: str, provider: str, *,
                        resume_from: str | None = None, run_id: str | None = None,
                        budget: dict | None = None,
                        template: str = "generic-cn") -> int:
    """End-to-end paper pipeline: evidence -> analysis -> paper -> review -> LaTeX."""
    from labagent.plugin import Context, EventKind, PluginManager, SessionLog
    from labagent.plugin.session_log import derive_session_id
    from labagent_runtime import BudgetConfig, RuntimeSession, BudgetExceeded
    from labagent_pipeline import assemble_paper
    from labagent_pipeline.paper_templates import (
        CONFERENCE_TEMPLATES, copy_style_files, get_template, skeleton_briefs,
    )
    import yaml

    # /goal support: an explicit CLI --template wins; otherwise the template
    # from the persisted research goal (.labagent/goal.json) is used.
    from labagent_goal import goal_prompt_block, load_goal
    goal = load_goal()
    if template == "generic-cn" and goal and goal.get("template"):
        template = goal["template"]
        print(f"  [goal] template from /goal: {template}")
    goal_block = goal_prompt_block(goal)
    if goal_block:
        print("  [goal] research goal injected into pipeline prompts")

    tpl_cfg = get_template(template)
    tpl_language = tpl_cfg["language"]
    tpl_skeleton = skeleton_briefs(template)

    logger = logging.getLogger("labagent")
    llm_call = _make_llm_call(provider)
    is_mock = (provider == "mock") or (_AUTO_CHAIN == ["mock"])
    logger.info("LLM provider: %s%s", provider, " (offline mock)" if is_mock else "")
    if is_mock:
        print("  [notice] No live LLM backend configured; running deterministic mock mode.")

    profile_data = yaml.safe_load(profile_path.read_text(encoding="utf-8")) or {}
    steps = list(profile_data.get("steps") or [
        "research", "debate", "modeling", "code", "writing", "review", "compile"
    ])
    session_id = resume_from or run_id or derive_session_id(profile_path.stem, problem)
    out_root = _ROOT / "outputs" / session_id
    out_root.mkdir(parents=True, exist_ok=True)
    if resume_from and (out_root / "runtime" / "checkpoint.json").exists():
        runtime = RuntimeSession(out_root)
        if runtime.manifest.profile != profile_path.stem:
            raise ValueError(f"resume profile mismatch: {runtime.manifest.profile} vs {profile_path.stem}")
        runtime.manifest.status = "running"
        runtime.save_manifest()
        runtime.trace("session/resumed", {"run_id": session_id})
    else:
        runtime = RuntimeSession.create(
            out_root, run_id=session_id, problem=problem, profile=profile_path,
            provider=provider, steps=steps, budget=BudgetConfig.from_dict(budget),
        )
        runtime.manifest.status = "running"
        runtime.save_manifest()
    log = SessionLog(session_id=session_id, root=out_root)
    ctx = Context()
    ctx.register("session_log", log)
    ctx.register("llm_call", llm_call)
    mgr = PluginManager(ctx, plugin_dirs=[])

    # ---- Core observability plugins ----
    for imp, kwargs in [
        ("labagent_metrics_plugin.MetricsPlugin", {"out_dir": out_root / "metrics"}),
        ("labagent_trace_plugin.TracePlugin", {"out_dir": out_root / "traces"}),
        ("labagent_cost_guard_plugin.CostGuardPlugin", {"max_tokens": 2_000_000}),
        ("labagent_llm_cache_plugin.LLMCachePlugin", {"cache_dir": out_root / "llm_cache"}),
    ]:
        try:
            mod_name, cls_name = imp.rsplit(".", 1)
            mgr.activate(getattr(__import__(mod_name, fromlist=[cls_name]), cls_name)(**kwargs))
        except ImportError:
            pass

    # ---- Evidence & analysis chain ----
    from labagent_data_analyzer import DataAnalyzerPlugin
    from labagent_ablation_runner import AblationRunnerPlugin
    from labagent_ablation_executor import AblationExecutorPlugin
    from labagent_code_self_heal import CodeSelfHealPlugin
    from labagent_code_retry import CodeRetryPlugin
    from labagent_experiment_runner import ExperimentRunnerPlugin
    from labagent_multi_seed import MultiSeedPlugin

    data_analyzer = DataAnalyzerPlugin(out_dir=out_root / "analysis")
    mgr.activate(data_analyzer)
    ablation_runner = AblationRunnerPlugin(
        llm_call=llm_call, out_dir=out_root / "ablations",
        max_proposals=2, baseline_only=True,
    )
    mgr.activate(ablation_runner)
    mgr.activate(AblationExecutorPlugin(
        llm_call=llm_call, timeout_s=60, out_dir=out_root / "ablations",
    ))
    mgr.activate(CodeSelfHealPlugin())
    mgr.activate(CodeRetryPlugin(max_retries=2))
    mgr.activate(ExperimentRunnerPlugin(timeout_s=60))
    multi_seed = MultiSeedPlugin(n_seeds=3, timeout_s=60)
    mgr.activate(multi_seed)

    # ---- Optional research / review / output plugins ----
    try:
        from labagent_parallel_research import ParallelResearchPlugin
        mgr.activate(ParallelResearchPlugin(out_dir=out_root / "directions", n_directions=3))
    except ImportError:
        pass
    try:
        from labagent_evidence_guard import EvidenceGuardPlugin
        evidence_guard = EvidenceGuardPlugin(out_dir=out_root / "evidence_audit", tolerance=0.05)
        mgr.activate(evidence_guard)
    except ImportError:
        evidence_guard = None
    try:
        from labagent_latex_writer import LatexWriterPlugin
        mgr.activate(LatexWriterPlugin(out_dir=out_root / "latex"))
    except ImportError:
        pass
    try:
        from labagent_evolution import EvolutionPlugin
        evolution_plugin = EvolutionPlugin(max_entries=20)
        mgr.activate(evolution_plugin)
    except ImportError:
        evolution_plugin = None
    try:
        from labagent_data_grounding import DataGroundingPlugin
        grounding_plugin = DataGroundingPlugin(data_dir=_ROOT / "pilot_data")
        mgr.activate(grounding_plugin)
    except ImportError:
        grounding_plugin = None
    try:
        from labagent_paper_search import PaperSearchPlugin
        paper_search = PaperSearchPlugin(max_papers=8)
    except ImportError:
        paper_search = None

    evolution_context = ""
    if evolution_plugin is not None:
        lessons = evolution_plugin.load_recent_lessons(n=5)
        if lessons:
            evolution_context = EvolutionPlugin._format_lessons_for_prompt(lessons)

    # Event capture (registered AFTER plugins so all plugin emissions are seen)
    exp_events: list[dict] = []
    ctx.on("experiment/result", lambda ev: exp_events.append(ev))
    dir_events: list[dict] = []
    ctx.on("research/directions", lambda ev: dir_events.append(ev))
    incomplete_events: list[dict] = []
    ctx.on("experiment/incomplete", lambda ev: incomplete_events.append(ev))
    retry_events: list[dict] = []
    ctx.on("code/retry", lambda ev: retry_events.append(ev))
    evidence_summaries: list[dict] = []
    ctx.on("evidence/summary", lambda ev: evidence_summaries.append(ev))

    log.append(EventKind.SESSION_START, {
        "run_id": session_id, "problem": problem[:200], "profile": profile_path.stem,
        "steps": steps, "provider": provider,
    })
    ctx.emit("session/start", {"run_id": session_id, "problem": problem[:200]})

    results, prior_outputs, total_tokens = runtime.resume_context() if resume_from else ({}, {}, 0)
    grounding_block = ""
    if grounding_plugin is not None:
        try:
            grounding_block = grounding_plugin.get_dataset_block()
        except Exception:
            pass
    literature_block = ""
    literature: list[dict] = []
    if paper_search is not None:
        try:
            literature_block, literature = paper_search.search_with_papers(problem, language=tpl_language)
            logger.info("arxiv: retrieved %d real papers", len(literature))
        except Exception as e:
            logger.warning("arxiv search failed: %s", e)

    code_retries = 0
    for step in steps:
        if step in results and runtime.steps.get(step) and runtime.steps[step].status == "succeeded":
            continue
        started_at = runtime.mark_step_running(step)
        try:
            runtime.check_budget(step=step)
        except BudgetExceeded as exc:
            runtime.mark_step_done(step, result={"error": str(exc)}, started_at=started_at,
                                   status="budget_exceeded", error=str(exc))
            runtime.finalize(status="budget_exceeded")
            logger.error("budget exceeded at step %s: %s", step, exc)
            return 4
        ctx.emit("step/start", {"step": step, "run_id": session_id, "problem": problem})
        log.append(EventKind.STEP_START, {"step": step})
        runner = _make_step_runner(llm_call, step, problem, prior_outputs,
                                   evolution_context, grounding_block,
                                   literature_block if step == "research" else "",
                                   output_language=tpl_language,
                                   goal_block=goal_block)
        result = await runner({"step": step}, ctx)
        n_before = len(exp_events)
        step_end_payload = {
            "step": step, "run_id": session_id,
            "work_dir": str(out_root / "evidence"),
            "result": result, "tokens": result.get("tokens", 0),
        }
        ctx.emit("step/end", step_end_payload)

        # ---- Code self-heal loop: driven by actual experiment results ----
        if step == "code":
            for attempt in range(2):
                main_exp = next((e for e in exp_events[n_before:] if e.get("is_baseline")), None)
                if (main_exp and main_exp.get("returncode") == 0
                        and _has_metric_lines(main_exp.get("stdout", ""))
                        and not _looks_toy_metrics(main_exp.get("stdout", ""))):
                    break
                code_retries += 1
                stderr_tail = (main_exp or {}).get("stderr", "")[-800:]
                if main_exp and main_exp.get("returncode") != 0:
                    reason = "code_error"
                elif main_exp and _looks_toy_metrics(main_exp.get("stdout", "")):
                    reason = "toy_metrics"
                else:
                    reason = "no_metric_lines"
                fix_user = (
                    f"上一版 Python 代码执行失败或无有效指标 (reason={reason})。\n\n"
                    f"stderr / 诊断:\n```\n{stderr_tail or '未输出 metric_name: value 指标'}\n```\n\n"
                    "请输出**完整、可直接运行的修正版代码**，用 ```python``` 包裹，"
                    "必须包含 `if __name__ == \"__main__\":` 块，并 print 至少 2 个 "
                    "`metric_name: value` 格式的真实指标。只输出代码，不要解释。\n\n"
                    "**反偷懒红线**:严禁输出占位符/玩具代码(对 1..N 求和、打印常量、"
                    "与建模方案无关的 metric_sum/metric_average 等)。指标必须来自对"
                    "建模方案中具体模型的真实计算;复杂时可合理缩小规模,但必须保留"
                    "核心模型结构。玩具指标会被检测并判为失败。"
                )
                print(f"\n  ↻ code self-heal attempt {attempt + 1}/2 ({reason})...")
                try:
                    resp = llm_call("你是 Python 工程师。修复代码直到能直接运行并输出真实指标。",
                                    fix_user, max_tokens=8000)
                    raw = resp.get("choices", [{}])[0].get("message", {}).get("content", "")
                    from step_postprocess import process_step as _ps
                    proc = _ps("code", raw)
                    content = proc.get("code", raw)
                    result = {
                        "step": "code", "output": content, "processed": proc,
                        "raw_output": raw,
                        "tokens": resp.get("usage", {}).get("total_tokens", 0),
                        "duration_s": 0,
                        "finish_reason": resp.get("choices", [{}])[0].get("finish_reason", ""),
                        "truncation_warning": "",
                    }
                    n_before = len(exp_events)
                    retry_events.clear()
                    incomplete_events.clear()
                    step_end_payload["result"] = result
                    ctx.emit("step/end", step_end_payload)
                except Exception as e:
                    logger.warning("code self-heal failed: %s", e)
                    break

            main_exp = next((e for e in exp_events[n_before:] if e.get("is_baseline")), None)
            if main_exp:
                result["returncode"] = main_exp.get("returncode")
                result["stdout"] = main_exp.get("stdout", "")[:4000]
                result["stderr"] = main_exp.get("stderr", "")[-1000:]
                result["experiment_script"] = main_exp.get("script_path", "")
                if (main_exp.get("returncode") == 0
                        and _has_metric_lines(main_exp.get("stdout", ""))
                        and not _looks_toy_metrics(main_exp.get("stdout", ""))):
                    multi_seed.run_baseline({
                        "run_id": session_id, "code": main_exp.get("code", ""),
                    })

        runtime.mark_step_done(step, result=result, started_at=started_at,
                               output_text=result.get("output", ""),
                               tokens=result.get("tokens", 0),
                               status="failed" if "error" in result else "succeeded")
        log.append(EventKind.STEP_END, {
            "step": step, "tokens": result.get("tokens", 0),
            "duration_s": result.get("duration_s"),
            "preview": (result.get("output") or result.get("error", ""))[:300],
        })
        results[step] = result
        prior_outputs[step] = result.get("output", "")
        total_tokens += result.get("tokens", 0)
        out = result.get("output", "")
        if out:
            print(f"\n=== [{step}] ({result.get('tokens', 0)} tokens) ===\n{out[:800]}\n")

    # ---- LLM polish pass: notes -> academic prose + LaTeX math ----
    # Raw step outputs type-set poorly: the research notes dump worksheet
    # headings as the Introduction, and the modeling JSON carries ASCII-math
    # ("L=sum_tau sum_{i,h} ...") that renders as garbage in the PDF. The
    # polish pass rewrites both into publication prose; all math must stay in
    # $...$ spans because the LaTeX writer preserves only those.
    # Polish prompts follow the system-carries-rules / user-carries-data split:
    # putting the rules inside the user prompt caused the model to ECHO the
    # instructions back as prose, which then flowed into the paper.
    SYS_POLISH_INTRO_ZH = (
        "你是学术论文改写专家。任务:把文献调研阶段的原始笔记改写成论文的 "
        "Introduction。规则:\n"
        "1. 学术散文体,结构:研究背景与动机 → 问题定义 → 现有方法不足"
        "(简要,保留 [n] 引用编号) → 本文贡献(必须与实际方法一致,不新增组件)。\n"
        "2. 严禁工作笔记式标题;严禁编造具体数字;贡献只做定性陈述;\n"
        "3. 数学符号一律用 $...$ 包裹的 LaTeX;\n"
        "4. 直接输出 Introduction 正文,不要任何解释、不要复述任务要求。\n\n"
        "会议结构要求:\n" + tpl_skeleton
    )
    SYS_POLISH_METHOD_ZH = (
        "你是学术论文改写专家。任务:把数学建模方案的 JSON 规格(含伪代码式公式)"
        "改写成规范的 Methodology 章节。规则:\n"
        "1. 学术散文体;所有数学符号与公式一律用 $...$ 包裹的 LaTeX 数学;"
        "核心目标函数单独成行;禁止 sum_tau/mean(...) 等伪代码写法;\n"
        "2. 结构:模型概述 → 模型构建 → 损失函数(逐项解释) → 校准策略 → "
        "评价指标定义 → 基线设置(按方案的实际情况组织);\n"
        "3. 禁止出现 JSON 字段名与 bullet 式规格;只使用方案中真实存在的组件、"
        "假设与指标,不得新增;保留 Assumptions 与 Notation 小节;\n"
        "4. 直接输出 Methodology 正文,不要任何解释、不要复述任务要求。\n\n"
        "会议结构要求:\n" + tpl_skeleton
    )
    USER_POLISH_INTRO_ZH = (
        "请基于以下材料撰写论文 Introduction 正文。\n\n"
        "【实际方法】\n{method_summary}\n\n【原始笔记】\n{notes}"
    )
    USER_POLISH_METHOD_ZH = "请基于以下建模方案撰写 Methodology 章节正文。\n\n【建模方案】\n{plan}"

    SYS_POLISH_INTRO_EN = (
        "You are an academic rewriting expert. Task: rewrite the raw "
        "literature-review notes into a proper paper Introduction. Rules:\n"
        "1. Academic prose: background & motivation → problem definition → "
        "limitations of existing work (brief, keep [n] citations) → "
        "contributions (must match the actual method; no invented components).\n"
        "2. No worksheet headings; never fabricate numbers; qualitative "
        "contributions only.\n"
        "3. All math symbols in $...$ LaTeX.\n"
        "4. Output the Introduction body only — no explanations, never echo "
        "these instructions.\n\n"
        "Venue structure requirements:\n" + tpl_skeleton
    )
    SYS_POLITH_METHOD_EN = (
        "You are an academic rewriting expert. Task: rewrite the JSON "
        "modelling plan (pseudo-code style formulas) into a proper Methodology "
        "section. Rules:\n"
        "1. Academic prose; all math in $...$ LaTeX spans; core objective on "
        "its own line; no pseudo-code like sum_tau or mean(...).\n"
        "2. Structure: overview → model construction → loss (term by term) → "
        "calibration → metric definitions → baselines (organise by the plan's "
        "actual content).\n"
        "3. Never mention JSON field names or bullet specs; only use components, "
        "assumptions and metrics that exist in the plan; keep Assumptions and "
        "Notation subsections.\n"
        "4. Output the Methodology body only — no explanations, never echo "
        "these instructions.\n\n"
        "Venue structure requirements:\n" + tpl_skeleton
    )
    USER_POLISH_INTRO_EN = (
        "Write the paper Introduction body from the materials below.\n\n"
        "[Actual method]\n{method_summary}\n\n[Raw notes]\n{notes}"
    )
    USER_POLISH_METHOD_EN = (
        "Write the Methodology section body from the modelling plan below.\n\n"
        "[Modelling plan]\n{plan}"
    )

    # Instruction-echo detector: the polish LLM occasionally copies the task
    # instructions back as prose (page-filling garbage). Any such output must
    # be discarded so the assembler falls back to raw cleaned step output.
    _ECHO_MARKERS = (
        "直接输出正文", "不要解释", "不要复述", "严禁", "不得新增",
        "保留 [n]", "保留[n]", "不要编造", "不要标题", "不要编号",
        "改写成论文", "改写成论文的", "学术散文体", "会议结构要求",
        "任务要求", "输出正文,不要", "不要前后缀",
        "output the body text only", "never echo", "no explanations",
        "do not fabricate", "venue structure requirements",
    )

    def _polish_quality_ok(text: str) -> bool:
        if not text or len(text.strip()) < 300:
            return False
        hits = sum(1 for m in _ECHO_MARKERS if m in text)
        # A real section never quotes the task instructions; even 2 distinct
        # echo markers means the model copied the prompt.
        return hits < 2

    async def _polish_intro() -> str:
        plan = (results.get("modeling") or {}).get("output", "")
        notes = (results.get("research") or {}).get("output", "")
        if not notes or not plan:
            return ""
        if tpl_language == "en":
            sys_p, user_p = SYS_POLISH_INTRO_EN, USER_POLISH_INTRO_EN
        else:
            sys_p, user_p = SYS_POLISH_INTRO_ZH, USER_POLISH_INTRO_ZH
        resp = llm_call(sys_p,
                        user_p.format(method_summary=plan[:3000], notes=notes[:6000]),
                        max_tokens=3500)
        out = (resp.get("choices", [{}])[0].get("message", {}).get("content", "") or "").strip()
        if not _polish_quality_ok(out):
            logger.warning("polish intro rejected by quality gate (echo markers)")
            return ""
        return out

    async def _polish_method() -> str:
        plan = (results.get("modeling") or {}).get("output", "")
        if not plan:
            return ""
        if tpl_language == "en":
            sys_p, user_p = SYS_POLITH_METHOD_EN, USER_POLISH_METHOD_EN
        else:
            sys_p, user_p = SYS_POLISH_METHOD_ZH, USER_POLISH_METHOD_ZH
        resp = llm_call(sys_p, user_p.format(plan=plan[:8000]), max_tokens=5000)
        out = (resp.get("choices", [{}])[0].get("message", {}).get("content", "") or "").strip()
        if not _polish_quality_ok(out):
            logger.warning("polish method rejected by quality gate (echo markers)")
            return ""
        return out

    polished_intro, polished_method = "", ""
    if not is_mock:
        try:
            polished_method = await _polish_method()
            if polished_method:
                print(f"\n=== [polish:method] ({len(polished_method)} chars) ===")
        except Exception as e:
            logger.warning("polish method failed: %s", e)
        try:
            polished_intro = await _polish_intro()
            if polished_intro:
                print(f"\n=== [polish:intro] ({len(polished_intro)} chars) ===")
        except Exception as e:
            logger.warning("polish intro failed: %s", e)

    def _compose_paper() -> str:
        return assemble_paper(
            problem=problem, results=results, data_analyzer=data_analyzer,
            literature=literature,
            directions=[e for d in dir_events for e in (d.get("directions") or [])],
            review=review_payload, audit=final_audit,
            exp_events=exp_events,
            llm_call=llm_call,
            code_path=(results.get("code") or {}).get("experiment_script", ""),
            run_id=session_id,
            language=tpl_language,
            intro_override=polished_intro,
            method_override=polished_method,
        )

    # ---- Self-review + self-refine loop ----
    from labagent_self_reviewer import SelfReviewerPlugin
    from labagent_self_refine import SelfRefinePlugin
    from labagent_flow_reviewer import FlowReviewerPlugin
    sr = SelfReviewerPlugin(llm_call=llm_call, out_dir=out_root / "reviews")
    refine_helper = SelfRefinePlugin(llm_call=llm_call, out_dir=out_root / "refine")
    fr = FlowReviewerPlugin(llm_call=llm_call, out_dir=out_root / "reviews")
    review_payload = None
    flow_payload: dict | None = None
    final_audit = {}
    refine_history: list[dict] = []
    review_rounds = 0

    def _run_review(tag: str, md: str) -> dict | None:
        try:
            (out_root / "reviews").mkdir(parents=True, exist_ok=True)
            payload = sr.review_paper(md, run_id=tag, output_language=tpl_language)
            (out_root / "reviews" / f"{tag}-review.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8",
            )
            return payload
        except Exception as e:
            logger.warning("self-review failed (%s): %s", tag, e)
            return None

    def _run_flow_review(tag: str, md: str) -> dict | None:
        """Independent flow/logic audit (snags, unclear, coined terms, run-ons)."""
        if is_mock:
            return None
        try:
            payload = fr.review_flow(md, run_id=tag, output_language=tpl_language,
                                     skeleton_briefs=tpl_skeleton)
            (out_root / "reviews" / f"{tag}-flow.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8",
            )
            n_issues = len(payload.get("issues") or [])
            print(f"\n  🔎 flow review: score={payload.get('flow_score')} "
                  f"issues={n_issues}")
            return payload
        except Exception as e:
            logger.warning("flow review failed (%s): %s", tag, e)
            return None

    paper_md = _compose_paper()
    review_payload = _run_review(session_id, paper_md)
    review_rounds += 1
    flow_payload = _run_flow_review(f"{session_id}", paper_md)

    for it in range(1, 3):
        scores = (review_payload or {}).get("scores") or {}
        avg = sum(scores.values()) / len(scores) if scores else 0.0
        if not scores or avg >= 3.0:
            break
        print(f"\n  ⚡ Self-refine round {it} (review avg={avg:.2f} < 3.0)")
        # Merge independent flow-review issues into the refine feedback so the
        # rewrite addresses snag/unclear/coined-term/run-on problems too.
        review_for_refine = dict(review_payload or {})
        if flow_payload:
            flow_lines = [
                f"[flow:{it.get('type')}] {it.get('quote', '')} -> {it.get('fix', '')}"
                for it in (flow_payload.get("issues") or [])
            ]
            review_for_refine["major_issues"] = (
                list(review_for_refine.get("major_issues") or []) + flow_lines
            )
        code_rw, writing_rw = refine_helper.get_refine_prompts(
            review_for_refine, output_language=tpl_language)
        results_table = data_analyzer.build_table() if data_analyzer.collected else ""
        try:
            resp = llm_call(code_rw, problem + "\n\n【真实实验结果】\n" + results_table,
                            max_tokens=8000)
            raw = resp.get("choices", [{}])[0].get("message", {}).get("content", "")
            from step_postprocess import process_step as _ps
            proc = _ps("code", raw)
            code = proc.get("code", raw)
            ev = ExperimentRunnerPlugin(timeout_s=60)._run_code(
                _extract_code_block(code), run_id=f"{session_id}-refine{it}",
                work_dir=out_root / "evidence",
            )
            ev.update({
                "step": "code", "run_id": f"{session_id}-refine{it}",
                "is_refine": True, "code": _extract_code_block(code),
            })
            exp_events.append(ev)
            if (ev.get("returncode") == 0 and _has_metric_lines(ev.get("stdout", ""))
                    and not _looks_toy_metrics(ev.get("stdout", ""))):
                data_analyzer._on_experiment(ev)
                results["code"] = {
                    "step": "code", "output": code, "processed": proc,
                    "raw_output": raw, "returncode": 0,
                    "tokens": resp.get("usage", {}).get("total_tokens", 0),
                    "experiment_script": ev.get("script_path", ""),
                }
                prior_outputs["code"] = code
                total_tokens += resp.get("usage", {}).get("total_tokens", 0)
                multi_seed.run_baseline({"run_id": f"{session_id}-refine{it}", "code": ev["code"]})
                print(f"    ✓ refined experiment succeeded (rc=0)")
            else:
                print(f"    ✗ refined experiment failed (rc={ev.get('returncode')})")
        except Exception as e:
            logger.warning("refine code failed: %s", e)
        try:
            resp_w = llm_call(writing_rw, problem + "\n\n【真实实验结果】\n" + results_table,
                              max_tokens=4000)
            raw_w = resp_w.get("choices", [{}])[0].get("message", {}).get("content", "")
            from step_postprocess import process_step as _ps
            proc_w = _ps("writing", raw_w)
            results["writing"] = {
                "step": "writing", "output": raw_w, "processed": proc_w,
                "tokens": resp_w.get("usage", {}).get("total_tokens", 0),
            }
            total_tokens += resp_w.get("usage", {}).get("total_tokens", 0)
        except Exception as e:
            logger.warning("refine writing failed: %s", e)
        paper_md = _compose_paper()
        new_review = _run_review(f"{session_id}-refine{it}", paper_md)
        review_rounds += 1
        flow_payload = _run_flow_review(f"{session_id}-refine{it}", paper_md)
        new_scores = (new_review or {}).get("scores") or {}
        new_avg = sum(new_scores.values()) / len(new_scores) if new_scores else 0
        refine_history.append({"round": it, "avg_before": avg, "avg_after": new_avg})
        print(f"    📊 review avg: {avg:.2f} → {new_avg:.2f}")
        if new_review:
            review_payload = new_review
        if new_avg >= 3.0:
            break

    paper_md = _compose_paper()
    paper_path = out_root / "paper.md"
    paper_path.write_text(paper_md, encoding="utf-8")

    # Final session/end: triggers LatexWriterPlugin and EvidenceGuardPlugin
    ctx.emit("session/end", {
        "run_id": session_id,
        "paper_md": paper_md,
        "paper_path": str(paper_path),
        "template": template,
        "review": review_payload,
        "stage_results": {
            s: {"status": "failed" if "error" in r else "completed", "error": r.get("error", "")}
            for s, r in results.items()
        },
    })
    log.append(EventKind.SESSION_END, {
        "run_id": session_id, "total_tokens": total_tokens,
        "review_rec": (review_payload or {}).get("recommendation", "unknown"),
    })

    # Persist structured events as evidence
    evidence_dir = out_root / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    for i, ev in enumerate(exp_events):
        (evidence_dir / f"experiment_{i}.json").write_text(
            json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8",
        )
    for i, ev in enumerate(incomplete_events):
        (evidence_dir / f"incomplete_{i}.json").write_text(
            json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8",
        )
    for i, ev in enumerate(ab_events_from_disk(out_root / "ablations")):
        (out_root / "ablations" / f"event_{i}.json").write_text(
            json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8",
        )

    if evidence_summaries:
        final_audit = evidence_summaries[-1]
    elif evidence_guard is not None:
        final_audit = getattr(evidence_guard, "last_audit", {}) or {}

    latex_path = out_root / "latex" / f"{session_id}.tex"
    style_info = copy_style_files(template, latex_path.parent)
    if style_info["missing"]:
        print(f"  [warn] template styles missing (compile may fall back): {style_info['missing']}")
    compile_info = compile_latex_pdf(latex_path)
    if compile_info["compiled"]:
        print(f"  pdf: {compile_info['pdf_path']}")
    else:
        print(f"  [warn] LaTeX compile skipped/failed: {compile_info.get('reason') or compile_info.get('tail', '')[-160:]}")
    pipeline_stats = {
        "pdf_path": str(Path(compile_info["pdf_path"]).relative_to(out_root)) if compile_info["compiled"] else "n/a",
        "latex_compiled": compile_info["compiled"],
        "experiments": len(exp_events),
        "experiments_ok": sum(1 for e in exp_events if e.get("returncode") == 0),
        "code_retries": code_retries,
        "multi_seed_runs": sum(1 for e in exp_events if e.get("is_seed")),
        "ablations": sum(1 for e in exp_events if e.get("is_ablation")),
        "review_rounds": review_rounds,
        "final_recommendation": (review_payload or {}).get("recommendation", "n/a"),
        "paper_path": "paper.md",
        "latex_path": str(latex_path.relative_to(out_root)) if latex_path.exists() else "n/a",
        "refine_history": refine_history,
        "mock_mode": is_mock,
    }
    runtime.finalize(status="completed", extra_files=["paper.md", "run_report.md"],
                     audit=final_audit, pipeline=pipeline_stats)
    mgr.shutdown()
    print(f"\n=== 落盘 ===\n  paper: {paper_path}\n  latex: {latex_path if latex_path.exists() else 'n/a'}"
          f"\n  report: {out_root / 'run_report.md'}\n  evidence: {evidence_dir}"
          f"\n  total tokens: {total_tokens}")
    print(f"  experiments: {pipeline_stats['experiments_ok']}/{pipeline_stats['experiments']} ok"
          f" · seeds: {pipeline_stats['multi_seed_runs']}"
          f" · ablations: {pipeline_stats['ablations']}"
          f" · review: {pipeline_stats['final_recommendation']}")
    return 0


def ab_events_from_disk(directory: Path) -> list[dict]:
    """Return ablation proposal records persisted by AblationRunnerPlugin."""
    if not directory.exists():
        return []
    out = []
    for p in sorted(directory.glob("*-ablation.json")):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            pass
    return out


def _build_paper(problem: str, results: dict, total_tokens: int, profile: str,
                 data_analyzer=None, llm_call=None) -> str:
    """Compose a single Markdown summarizing the run output as a paper draft.

    Structure follows a real paper (not a step-by-step log):
        # Title (from problem)
        ## Abstract (from writing step)
        ## 1. Introduction & Background (from research step)
        ## 2. Method (from modeling step)
        ## 3. Implementation (from code step)
        ## 4. Conclusion (from compile step)

    Debate/review are kept separately under the `reviews/` dir, not in
    the paper body (so the paper itself is publication-shaped, not a
    log of internal steps).
    """
    title = problem.strip()[:100].rstrip() or "LabAgent Generated Paper"
    lines = [
        f"# {title}",
        "",
        f"**Profile**: {profile} · **LLM tokens**: {total_tokens:,} · **Steps**: "
        + ", ".join(s for s in results if s not in ("debate", "review")),
        "",
        "---",
        "",
    ]

    # Abstract
    if "writing" in results:
        w = results["writing"]
        # prefer the structured abstract
        proc = w.get("processed") or {}
        abstract = proc.get("abstract") or w.get("output", "")
        kws = proc.get("keywords", [])
        lines += ["## Abstract", "", abstract.strip(), ""]
        if kws:
            lines += [f"**Keywords:** {'; '.join(kws)}", ""]
        lines += ["---", ""]

    # 1. Introduction & Background
    if "research" in results:
        r = results["research"]
        body = r.get("output", "")
        # If the body still contains thinking traces or section prompts,
        # fall back to the raw + a warning. Otherwise use it as-is.
        if any(think in body for think in ("Let me ", "The user is", "I need to")):
            body = "_(Research background was generated with thinking traces; see session log for full LLM output.)_"
        lines += ["## 1. Introduction & Background", "", body.strip(), "", "---", ""]

    # 2. Method (from modeling)
    if "modeling" in results:
        m = results["modeling"]
        body = m.get("output", "")
        if any(think in body for think in ("Let me ", "The user is", "I need to")):
            body = "_(Mathematical model was not cleanly produced; see session log for raw LLM output.)_"
        lines += ["## 2. Method / Mathematical Formulation", "", body.strip(), "", "---", ""]

    # 3. Implementation (from code) — show head of the code; if it
    # was truncated (no main / no print), surface a warning.
    if "code" in results:
        c = results["code"]
        body = c.get("output", "")
        truncation_warn = c.get("truncation_warning", "")
        if not body.strip().startswith("```"):
            body = "```python\n" + body.strip() + "\n```"
        # If truncated, show only the first 2000 chars + warning
        if truncation_warn:
            lines += [
                "## 3. Implementation", "",
                "_Code step output was truncated by the model; only the head is shown._",
                "",
                body[:2000] + "\n\n... _(truncated, see session log for full code)_",
                "",
                truncation_warn, "",
                "---", "",
            ]
        else:
            lines += ["## 3. Implementation", "", body, "", "---", ""]

    # 4. Results & Analysis — uses REAL numbers from executed experiments
    # (not LLM-fabricated percentages). This is the key "no hallucination"
    # section: every figure here came from a real subprocess run.
    if data_analyzer is not None and data_analyzer.collected:
        try:
            lines += [data_analyzer.build_results_with_narrative(
                problem=problem, llm_call=llm_call,
            ), "---", ""]
        except Exception as e:
            import logging as _logging
            _logging.getLogger("labagent").warning("results narrative failed: %s", e)
            lines += [data_analyzer.build_results_md(), "---", ""]
        # Add statistical summary if multi-seed data available
        if data_analyzer is not None:
            stats_section = data_analyzer.build_stats_summary()
            if stats_section:
                lines += [stats_section, "---", ""]
    else:
        lines += [
            "## 4. Results & Analysis", "",
            "_No successful experiment runs were captured; cannot produce"
            " data-grounded results._", "",
            "---", "",
        ]

    # 5. Conclusion
    if "compile" in results:
        comp = results["compile"]
        body = comp.get("output", "")
        if any(think in body for think in ("Let me ", "Counting", "About ", "Now I ")):
            body = "_(One-line summary was not cleanly produced; see session log.)_"
        lines += ["## 5. Conclusion", "", body.strip(), ""]

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="LabAgent plugin-based pipeline runner")
    parser.add_argument("--profile", type=str, default="full",
                        help="profile name (yaml file under profiles/, no .yaml)")
    parser.add_argument("--problem", type=str, default="",
                        help="problem statement")
    parser.add_argument("--provider",
                        choices=["auto", "mock", "minimax", "minimax-local", "spark", "deepseek",
                                 "custom", "custom2"],
                        default="auto",
                        help="LLM provider (default: auto, tries each in fallback chain)")
    from labagent_pipeline.paper_templates import CONFERENCE_TEMPLATES as _TPL
    parser.add_argument("--template",
                        choices=sorted(_TPL),
                        default="generic-cn",
                        help="Paper template (generic-cn, iclr2026, neurips2026, acl)")
    parser.add_argument("--list-profiles", action="store_true",
                        help="print available profiles and exit")
    parser.add_argument("--profiles-dir", type=Path,
                        default=_ROOT / "profiles")
    parser.add_argument("--verbose", "-v", action="store_true")
    parser.add_argument("--resume", type=str, default=None,
                        help="resume an existing run_id from its last checkpoint")
    parser.add_argument("--run-id", type=str, default=None,
                        help="explicit run id for the output directory")
    parser.add_argument("--max-total-tokens", type=int, default=2_000_000)
    parser.add_argument("--max-wall-seconds", type=float, default=3600.0)
    parser.add_argument("--max-step-seconds", type=float, default=600.0)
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
    budget = {
        "max_total_tokens": args.max_total_tokens,
        "max_wall_seconds": args.max_wall_seconds,
        "max_step_seconds": args.max_step_seconds,
    }
    return asyncio.run(_run_pipeline(profile_path, args.problem, args.provider,
                                     resume_from=args.resume, run_id=args.run_id,
                                     budget=budget, template=args.template))


if __name__ == "__main__":
    sys.exit(main())
