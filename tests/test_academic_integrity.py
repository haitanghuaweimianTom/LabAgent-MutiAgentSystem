"""Comprehensive test suite for Academic Integrity, Anti-Overclaiming, Anti-Defensive Writing,
Anti-AI Clichés, and Anti-Strawman Baseline Benchmarking.
"""

from typing import Dict, List
import pytest

from src.tools.novelty_matrix import (
    NoveltyVerificationEngine,
    audit_academic_style,
    sanitize_academic_text,
    UNSUPPORTED_CLAIM_PATTERNS,
    DEFENSIVE_WRITING_PATTERNS,
    AI_CLICHE_PATTERNS,
    STRAWMAN_BASELINE_PATTERNS,
)
from src.workflow.research_workflow import (
    _CODE_GENERATION_PROMPT,
    _PEER_REVIEW_PROMPT,
    _generate_reproducible_benchmark_script,
)


def test_overclaim_detection_chinese_and_english():
    """Verify detection of boastful, unsubstantiated overclaims."""
    engine = NoveltyVerificationEngine()

    overclaim_text_en = (
        "This is a groundbreaking breakthrough that completely solves dynamic graph dispatch. "
        "Our method is the first time ever to achieve flawless and unprecedented performance."
    )
    detected_en = engine.detect_unsupported_claims(overclaim_text_en)
    assert len(detected_en) >= 2
    assert any("groundbreaking breakthrough" in d.lower() for d in detected_en)
    assert any("completely solves" in d.lower() for d in detected_en)

    overclaim_text_zh = "本工作具有重大开创性，是世界领先的重大突破，彻底解决了所有调度问题，全面碾压已有方法。"
    detected_zh = engine.detect_unsupported_claims(overclaim_text_zh)
    assert len(detected_zh) >= 2
    assert any("重大开创性" in d for d in detected_zh)
    assert any("彻底解决" in d for d in detected_zh)


def test_defensive_writing_detection():
    """Verify detection of self-sabotaging caveats, pre-emptive defensiveness, and apologetic hedging."""
    engine = NoveltyVerificationEngine()

    defensive_text_en = (
        "Admittedly, one might argue that our approach is limited. We merely observe that "
        "although our method is simple, we humbly submit this pre-emptive defensiveness note."
    )
    detected_en = engine.detect_defensive_writing(defensive_text_en)
    assert len(detected_en) >= 2
    assert any("admittedly" in d.lower() for d in detected_en)
    assert any("pre-emptive defensiveness" in d.lower() for d in detected_en)

    defensive_text_zh = "不得不承认，虽然我们的方法很简陋，或许有人会质疑，我们诚惶诚恐地给出防御性说明。"
    detected_zh = engine.detect_defensive_writing(defensive_text_zh)
    assert len(detected_zh) >= 2
    assert any("不得不承认" in d for d in detected_zh)
    assert any("防御性说明" in d for d in detected_zh)


def test_ai_cliche_detection():
    """Verify detection of formulaic AI telltales and stock filler words."""
    engine = NoveltyVerificationEngine()

    ai_cliche_text_en = (
        "In this study, we delve into the rich tapestry of deep learning. It is worth noting that "
        "our approach plays a pivotal role and stands as a testament to transformative potential, "
        "with zero drift across the entire evidence graph."
    )
    detected_en = engine.detect_ai_cliches(ai_cliche_text_en)
    assert len(detected_en) >= 3
    assert any("delve into" in d.lower() for d in detected_en)
    assert any("testament to" in d.lower() for d in detected_en)
    assert any("it is worth noting" in d.lower() for d in detected_en)

    ai_cliche_text_zh = "值得注意的是，深入探究这一领域为后续研究铺平了道路，提供了丰富图景和有力证明。"
    detected_zh = engine.detect_ai_cliches(ai_cliche_text_zh)
    assert len(detected_zh) >= 2
    assert any("值得注意的是" in d for d in detected_zh)
    assert any("深入探究" in d for d in detected_zh)


def test_sanitize_academic_text():
    """Verify that academic text sanitizer cleans overclaims, defensive hedging, and AI tropes while preserving empirical facts."""
    raw_draft = (
        "In this study, we delve into dynamic routing. It is worth noting that admittedly, "
        "our groundbreaking breakthrough completely solves the traffic problem. "
        "The model achieves an MSE of 0.0875 compared to 0.2447 for the baseline, "
        "representing a testament to a 64.25% improvement."
    )
    cleaned = sanitize_academic_text(raw_draft)

    # 1. AI tropes removed or replaced
    assert "delve into" not in cleaned.lower()
    assert "it is worth noting that" not in cleaned.lower()
    assert "testament to" not in cleaned.lower()

    # 2. Defensive hedging removed
    assert "admittedly" not in cleaned.lower()

    # 3. Overclaims toned down
    assert "groundbreaking breakthrough" not in cleaned.lower()
    assert "completely solves" not in cleaned.lower()

    # 4. Empirical data preserved exactly
    assert "0.0875" in cleaned
    assert "0.2447" in cleaned
    assert "64.25%" in cleaned


def test_audit_academic_style_dictionary():
    """Verify comprehensive multi-category style audit report."""
    mixed_text = (
        "Admittedly, this work is a revolutionary breakthrough that completely solves all issues. "
        "Moreover, it is worth noting that we delve into the rich tapestry of representations."
    )
    audit = audit_academic_style(mixed_text)
    assert isinstance(audit, dict)
    assert len(audit["overclaims"]) >= 1
    assert len(audit["defensive_writing"]) >= 1
    assert len(audit["ai_cliches"]) >= 1


def test_anti_strawman_baseline_in_code_generation_prompt():
    """Verify that code generation system prompt explicitly bans strawman baselines."""
    prompt = _CODE_GENERATION_PROMPT
    assert "ANTI-STRAWMAN BASELINE RULES" in prompt
    assert "MUST NOT deliberately handicap" in prompt
    assert "identical data preprocessing" in prompt
    assert "identical hyperparameter search/tuning budget" in prompt
    assert "competitive capacity" in prompt


def test_anti_strawman_baseline_in_peer_review_prompt():
    """Verify that peer review system prompt mandates baseline fairness auditing."""
    prompt = _PEER_REVIEW_PROMPT
    assert "Baseline Fairness Audit" in prompt
    assert "Check if the baseline was intentionally handicapped" in prompt
    assert "strawman" in prompt.lower()
    assert "penalize Rigor" in prompt


def test_reproducible_benchmark_script_fair_baseline_execution():
    """Verify that the generated benchmark script uses a well-regularized, tuned non-linear baseline."""
    code = _generate_reproducible_benchmark_script(
        baseline_name="Tuned Ridge Non-linear Baseline",
        proposed_name="Dual-Stream Interaction Net",
        ablation_name="w/o Interaction Stream",
        metric_name="MSE",
    )

    # 1. Must contain Anti-Strawman documentation
    assert "Anti-Strawman Baseline Protocol" in code
    assert "tuned Ridge regularization" in code

    # 2. Baseline must not be raw linear pinv: it must receive non-linear features and tuning grid
    assert "feat_base = np.hstack([X, np.tanh(X)])" in code
    assert "for alpha in [1e-4, 1e-3, 1e-2, 1e-1, 1.0, 10.0]:" in code

    # 3. Execute the code in an isolated scope to verify fair competitive execution
    local_env: Dict = {}
    exec(code, local_env)
    assert "run_experiment" in local_env


def test_hyperparameter_sensitivity_sweep_in_benchmark_script():
    """Verify that benchmark script contains hyperparameter sweep across interaction capacity k."""
    code = _generate_reproducible_benchmark_script()
    assert "param_sweep_k_" in code
    assert "[2, 4, 6, 8, 10]" in code


def test_context_guard_safe_truncate_preserves_head_and_tail():
    """Verify context truncation keeps head parameters and tail stacktrace while clipping massive middle logs."""
    from src.tools.context_guard import safe_truncate_context, get_recommended_max_tokens, repair_truncated_json_or_markdown

    head_snippet = "CONFIGURATION: seed=42, solver=pulp, alpha=0.01"
    middle_bloat = "DEBUG LOG LINE: iteration step data\n" * 5000  # ~175,000 chars
    tail_snippet = "FATAL ERROR Traceback (most recent call last): ZeroDivisionError in line 42"
    massive_text = f"{head_snippet}\n{middle_bloat}\n{tail_snippet}"

    truncated = safe_truncate_context(massive_text, max_chars=3000)

    # Must be under limit
    assert len(truncated) <= 3200
    # Head and tail must be preserved
    assert "CONFIGURATION: seed=42" in truncated
    assert "FATAL ERROR Traceback" in truncated
    # Middle bloat must be summarized
    assert "Context Guard: Truncated" in truncated


def test_context_guard_recommended_max_tokens_and_repair():
    """Verify dynamic token sizing and heuristic JSON/markdown fence repair."""
    from src.tools.context_guard import get_recommended_max_tokens, repair_truncated_json_or_markdown

    assert get_recommended_max_tokens("paper_assembly") == 6000
    assert get_recommended_max_tokens("code_generation") == 4000
    assert get_recommended_max_tokens("intent_classification") == 500

    # Unclosed markdown fence repair
    truncated_md = "Here is the code:\n```python\nprint(1)"
    repaired_md = repair_truncated_json_or_markdown(truncated_md)
    assert repaired_md.endswith("```")

    # Unclosed JSON brace repair
    truncated_json = '{"problem_id": "P1", "variables": {"x": 1'
    repaired_json = repair_truncated_json_or_markdown(truncated_json)
    assert repaired_json.count("{") == repaired_json.count("}")


def test_zero_placeholders_and_ai_leaks_detection():
    """Verify detection of placeholders (待定, TBD, xx) and AI authorship claims."""
    from src.tools.novelty_matrix import PLACEHOLDER_AND_AI_PATTERNS, audit_academic_style, sanitize_academic_text

    dirty_text = (
        "In this work, the baseline achieved an accuracy of xx%. [待定] We will evaluate on xx数据集. "
        "This draft was written by AI and generated by an AI agent with simulated peer-review."
    )
    audit = audit_academic_style(dirty_text)
    assert len(audit["placeholders_and_ai_leaks"]) >= 3

    # Sanitization should clean placeholder and AI references
    cleaned = sanitize_academic_text(dirty_text)
    assert "written by ai" not in cleaned.lower()
    assert "simulated peer-review" not in cleaned.lower()
    assert "待定" not in cleaned


def test_publication_figure_generation(tmp_path):
    """Verify that publication figure engine generates 300 DPI PNG and vector PDF."""
    from src.tools.publication_figures import generate_research_evaluation_figures

    fig_png, fig_pdf = generate_research_evaluation_figures(
        baseline_val=0.2447,
        proposed_val=0.0875,
        ablation_val=0.2447,
        sweep_dict={2: 0.1224, 4: 0.0957, 6: 0.0875, 8: 0.0866, 10: 0.0860},
        output_dir=tmp_path / "figures",
        metric_name="MSE",
        baseline_name="Tuned Baseline",
        proposed_name="Dual-Stream Net",
        ablation_name="w/o Interaction",
    )

    assert fig_png.exists()
    assert fig_pdf.exists()
    assert fig_png.stat().st_size > 1000
    assert fig_pdf.stat().st_size > 1000


def test_domain_adaptive_evaluator_routing():
    """Verify that domain evaluator assigns appropriate metrics and does not force FLOPs on Quant."""
    from src.tools.domain_evaluator import (
        DomainType,
        resolve_domain_from_text,
        get_domain_evaluation_profile,
    )

    # 1. Quant strategy should prioritize Sharpe/Drawdown and NOT require FLOPs
    quant_profile = get_domain_evaluation_profile("多因子量化选股与高频套利策略")
    assert quant_profile.domain == DomainType.QUANT
    assert "Sharpe Ratio" in quant_profile.primary_metrics
    assert "Maximum Drawdown (MDD)" in quant_profile.primary_metrics
    assert quant_profile.requires_complexity_profiler is False  # No artificial FLOPs!
    assert "FLOPs" in quant_profile.prohibited_or_irrelevant_metrics

    # 2. Vision should require FLOPs, Latency, and Grad-CAM
    cv_profile = get_domain_evaluation_profile("目标检测与图像语义分割架构")
    assert cv_profile.domain == DomainType.CV
    assert cv_profile.requires_complexity_profiler is True
    assert cv_profile.requires_latency_ms is True

    # 3. Time Series should require Horizon degradation
    ts_profile = get_domain_evaluation_profile("非平稳传感器时间序列预测")
    assert ts_profile.domain == DomainType.TIME_SERIES
    assert "MSE" in ts_profile.primary_metrics

    # 4. MCM / Operations Research should focus on Optimality Gap and Residuals
    or_profile = get_domain_evaluation_profile("城市共享单车动态调度混合整数规划")
    assert or_profile.domain == DomainType.MCM_OR
    assert "Objective Value" in or_profile.primary_metrics
    assert "Constraint Residual Bound (<= 1e-5)" in or_profile.primary_metrics


