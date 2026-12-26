"""Domain-Adaptive Evaluation Profiler.

Defines standardized scientific evaluation canon, mandatory metrics, and visualization
requirements tailored specifically to diverse academic subfields:
- CV (Computer Vision)
- NLP (Natural Language Processing & LLMs)
- QUANT (Quantitative Finance & Algorithmic Trading)
- TIME_SERIES (Time Series Forecasting & Anomaly Detection)
- MCM_OR (Operations Research & Mathematical Modeling)
- CORE_ML (General Machine Learning & Empirical Theory)

Strictly prevents metric mismatch (e.g. demanding FLOPs for low-frequency Quant strategies,
or demanding Sharpe ratio for Image Segmentation).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Set

logger = logging.getLogger(__name__)

__all__ = [
    "DomainType",
    "DomainEvaluationProfile",
    "resolve_domain_from_text",
    "get_domain_evaluation_profile",
]


class DomainType(str, Enum):
    CV = "computer_vision"
    NLP = "natural_language_processing"
    QUANT = "quantitative_finance"
    TIME_SERIES = "time_series"
    MCM_OR = "operations_research"
    CORE_ML = "general_machine_learning"


@dataclass
class DomainEvaluationProfile:
    """Evaluation profile defining required metrics, efficiency criteria, and characteristic figures."""

    domain: DomainType
    display_name: str
    primary_metrics: List[str]
    efficiency_metrics: List[str]
    requires_complexity_profiler: bool
    requires_latency_ms: bool
    requires_hyperparameter_sweep: bool
    characteristic_figures: List[str]
    prohibited_or_irrelevant_metrics: Set[str]
    scientific_justification: str


_DOMAIN_PROFILES: Dict[DomainType, DomainEvaluationProfile] = {
    DomainType.CV: DomainEvaluationProfile(
        domain=DomainType.CV,
        display_name="Computer Vision (CV)",
        primary_metrics=["mAP", "Top-1 Accuracy", "IoU", "PSNR", "SSIM"],
        efficiency_metrics=["FLOPs (GFLOPs)", "Trainable Params (M)", "FPS / Throughput", "Inference Latency (ms)"],
        requires_complexity_profiler=True,
        requires_latency_ms=True,
        requires_hyperparameter_sweep=True,
        characteristic_figures=["Qualitative Heatmaps (Grad-CAM / Attention Rollout)", "Efficiency-Accuracy Pareto Frontier"],
        prohibited_or_irrelevant_metrics={"Sharpe Ratio", "Sortino Ratio", "Maximum Drawdown", "Perplexity", "BLEU"},
        scientific_justification="Vision tasks strictly enforce FLOPs/Params/FPS tradeoffs to prevent cheating via oversized backbones.",
    ),
    DomainType.NLP: DomainEvaluationProfile(
        domain=DomainType.NLP,
        display_name="Natural Language Processing (NLP / LLM)",
        primary_metrics=["Perplexity", "BLEU / ROUGE", "Exact Match (EM)", "Task Accuracy"],
        efficiency_metrics=["Tokens per Second", "Time-to-First-Token (TTFT)", "KV-Cache VRAM Footprint", "Context Length Scaling"],
        requires_complexity_profiler=True,
        requires_latency_ms=True,
        requires_hyperparameter_sweep=True,
        characteristic_figures=["Context Scaling Length Curves", "Attention Distribution Matrix"],
        prohibited_or_irrelevant_metrics={"Sharpe Ratio", "Sortino Ratio", "Maximum Drawdown", "FPS", "IoU"},
        scientific_justification="Language systems evaluate throughput and KV-cache footprint rather than raw frame rates.",
    ),
    DomainType.QUANT: DomainEvaluationProfile(
        domain=DomainType.QUANT,
        display_name="Quantitative Finance & Strategy (Quant)",
        primary_metrics=["Sharpe Ratio", "Sortino Ratio", "Maximum Drawdown (MDD)", "Annualized Return (CAGR)", "Calmar Ratio"],
        efficiency_metrics=["Turnover Rate", "Slippage & Cost Tolerance", "Capacity / AUM Scale"],
        requires_complexity_profiler=False,  # Mid/low frequency quant cares about risk-adjusted returns, NOT model FLOPs!
        requires_latency_ms=False,
        requires_hyperparameter_sweep=True,
        characteristic_figures=["Cumulative PnL Equity Curve with Underwater Drawdown", "Monthly Returns Heatmap", "Regime Shift Stress Test"],
        prohibited_or_irrelevant_metrics={"FLOPs", "Params Count", "Perplexity", "BLEU", "mAP", "IoU"},
        scientific_justification="Quant strategy research strictly forbids artificial FLOPs metrics. Reviewers care exclusively about Risk-Adjusted Returns (Sharpe/Sortino) and Drawdown robustness.",
    ),
    DomainType.TIME_SERIES: DomainEvaluationProfile(
        domain=DomainType.TIME_SERIES,
        display_name="Time-Series Forecasting & Dynamics",
        primary_metrics=["MSE", "MAE", "WAPE", "SMAPE"],
        efficiency_metrics=["Trainable Parameters", "Multi-horizon Rollout Latency (ms)", "Memory Scaling"],
        requires_complexity_profiler=True,
        requires_latency_ms=True,
        requires_hyperparameter_sweep=True,
        characteristic_figures=["Forecast Horizon Degradation Curve (24/48/96/192/720)", "Seasonal STL Residual Decomposition"],
        prohibited_or_irrelevant_metrics={"Sharpe Ratio", "Sortino Ratio", "BLEU", "IoU", "mAP"},
        scientific_justification="Time-series evaluation emphasizes multi-step rollout horizons and temporal error propagation rather than financial portfolio metrics.",
    ),
    DomainType.MCM_OR: DomainEvaluationProfile(
        domain=DomainType.MCM_OR,
        display_name="Operations Research & Mathematical Modeling (MCM / ICM)",
        primary_metrics=["Objective Value", "Optimality Gap (%)", "Constraint Residual Bound (<= 1e-5)", "Feasibility Status"],
        efficiency_metrics=["Solver Wall-clock Time (s)", "Variable Count", "Constraint Count"],
        requires_complexity_profiler=False,
        requires_latency_ms=False,
        requires_hyperparameter_sweep=True,
        characteristic_figures=["Sensitivity Tornado Diagram (+-20%)", "Pareto Multi-Objective Frontier", "Dispatch Trajectory"],
        prohibited_or_irrelevant_metrics={"FLOPs", "Perplexity", "BLEU", "Sharpe Ratio", "IoU"},
        scientific_justification="Mathematical programming focuses on exact numerical constraints, dual slack variables, and optimality bounds rather than neural network FLOPs.",
    ),
    DomainType.CORE_ML: DomainEvaluationProfile(
        domain=DomainType.CORE_ML,
        display_name="Core Machine Learning & Theory",
        primary_metrics=["Generalization Error", "Empirical Test Loss", "AUROC / F1-Score"],
        efficiency_metrics=["Trainable Parameters", "Convergence Epochs / Steps", "Inference Latency (ms)"],
        requires_complexity_profiler=True,
        requires_latency_ms=True,
        requires_hyperparameter_sweep=True,
        characteristic_figures=["Hyperparameter Stability Basin Curve", "Loss Convergence Trajectory across Seeds"],
        prohibited_or_irrelevant_metrics={"Sharpe Ratio", "Sortino Ratio", "BLEU", "IoU"},
        scientific_justification="General ML focuses on generalization bounds, seed variance, and model capacity tradeoffs.",
    ),
}


def resolve_domain_from_text(text: str) -> DomainType:
    """Heuristically resolve academic domain from problem description or topic keywords."""
    clean = text.lower()

    if any(k in clean for k in ("quant", "trading", "stock", "portfolio", "sharpe", "drawdown", "financial", "hedge", "量化", "金融", "投资", "股票", "收益率")):
        return DomainType.QUANT
    elif any(k in clean for k in ("image", "vision", "cv", "object detection", "segmentation", "vit", "conv", "yolo", "图像", "视觉", "目标检测", "分割")):
        return DomainType.CV
    elif any(k in clean for k in ("nlp", "language", "translation", "llm", "text", "prompt", "bert", "gpt", "自然语言", "大模型", "问答", "文本")):
        return DomainType.NLP
    elif any(k in clean for k in ("time series", "sensor", "forecasting", "temporal", "arima", "traffic flow", "时间序列", "预测", "时序", "传感器")):
        return DomainType.TIME_SERIES
    elif any(k in clean for k in ("linear programming", "mcm", "icm", "optimization", "milp", "pulp", "routing", "调度", "规划", "运筹", "建模", "整数规划")):
        return DomainType.MCM_OR

    return DomainType.CORE_ML


def get_domain_evaluation_profile(domain: Union[str, DomainType]) -> DomainEvaluationProfile:
    """Retrieve the standard scientific evaluation profile for a specified domain."""
    if isinstance(domain, DomainType):
        return _DOMAIN_PROFILES.get(domain, _DOMAIN_PROFILES[DomainType.CORE_ML])

    # Try exact match
    for dt, profile in _DOMAIN_PROFILES.items():
        if domain.lower() in (dt.value, profile.display_name.lower()):
            return profile

    # Fallback heuristic
    dt = resolve_domain_from_text(domain)
    return _DOMAIN_PROFILES[dt]
