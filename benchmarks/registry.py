"""Benchmark Task Registry for LabAgent 2.0.

Defines standardized scientific research and mathematical modeling tasks for
continuous system evaluation against historical baselines.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional


class BenchmarkDomain(str, Enum):
    MCM_ICM = "mcm_icm"          # Mathematical Modeling Contest
    RESEARCH = "research"        # Academic Scientific Discovery / ML


@dataclass
class BenchmarkTask:
    task_id: str
    name: str
    domain: BenchmarkDomain
    problem_statement: str
    expected_problem_type: str
    data_files: List[str] = field(default_factory=list)
    key_metrics: List[str] = field(default_factory=list)
    evaluation_criteria: Dict[str, Any] = field(default_factory=dict)
    ground_truth_bounds: Optional[Dict[str, tuple[float, float]]] = None


class BenchmarkRegistry:
    """Registry holding standardized benchmark evaluation problems."""

    def __init__(self) -> None:
        self._tasks: Dict[str, BenchmarkTask] = {}

    def register(self, task: BenchmarkTask) -> None:
        self._tasks[task.task_id] = task

    def get(self, task_id: str) -> Optional[BenchmarkTask]:
        return self._tasks.get(task_id)

    def list_tasks(self, domain: Optional[BenchmarkDomain] = None) -> List[BenchmarkTask]:
        if domain is None:
            return list(self._tasks.values())
        return [t for t in self._tasks.values() if t.domain == domain]


# Global standard benchmark instances for Phase 0
default_registry = BenchmarkRegistry()

default_registry.register(
    BenchmarkTask(
        task_id="mcm_bike_sharing",
        name="Urban Bike-Sharing Dynamic Rebalancing",
        domain=BenchmarkDomain.MCM_ICM,
        problem_statement=(
            "针对城市共享单车早晚高峰供需失衡问题，建立动态调度优化数学模型。"
            "需定义站点容量约束、车辆调度转移守恒方程与运输总成本目标函数，"
            "并进行不同需求扰动下的参数敏感性分析。"
        ),
        expected_problem_type="mixed_integer_linear_programming",
        key_metrics=["total_cost", "unmet_demand_ratio", "solver_gap"],
        ground_truth_bounds={"unmet_demand_ratio": (0.0, 0.15)},
    )
)

default_registry.register(
    BenchmarkTask(
        task_id="mcm_sir_epidemic",
        name="SEIR Epidemic Dynamics Parameter Estimation",
        domain=BenchmarkDomain.MCM_ICM,
        problem_statement=(
            "基于区域感染人数时间序列，建立带有隔离与疫苗接种机制的扩展 SEIR 微分方程模型。"
            "采用数值优化方法估计基本再生数 R0 及感染率系数，并分析接种率提升对疫情拐点的影响。"
        ),
        expected_problem_type="ordinary_differential_equations",
        key_metrics=["r0", "rmse", "peak_day"],
        ground_truth_bounds={"r0": (1.1, 4.5)},
    )
)

default_registry.register(
    BenchmarkTask(
        task_id="research_ts_forecasting",
        name="Time-Series Forecasting with Ablation Study",
        domain=BenchmarkDomain.RESEARCH,
        problem_statement=(
            "针对非平稳工业传感器时间序列，设计融合时空注意力机制的预测模型。"
            "需设立标准 Baseline（ARIMA / MLP），并严格进行 Attention 机制消融实验，"
            "报告 3 个不同随机种子下的测试集 MSE/MAE 均值与标准差。"
        ),
        expected_problem_type="deep_learning_scientific_discovery",
        key_metrics=["mse_mean", "mse_std", "ablation_delta"],
        evaluation_criteria={"multi_seed_required": True, "seeds_count": 3},
    )
)
