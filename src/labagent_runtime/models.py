"""Data contracts for durable LabAgent runs."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class BudgetConfig:
    """Hard operational limits for one pipeline run."""
    max_total_tokens: int = 2_000_000
    max_wall_seconds: float = 3600.0
    max_step_seconds: float = 600.0
    max_retries_per_step: int = 2
    max_cost_usd: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "BudgetConfig":
        cfg = cls()
        if data:
            for k, v in data.items():
                if hasattr(cfg, k):
                    setattr(cfg, k, v)
        return cfg


@dataclass
class StepRecord:
    step: str
    status: str                      # pending | running | succeeded | failed | skipped | budget_exceeded
    attempt: int = 0
    duration_s: float = 0.0
    tokens: int = 0
    output_sha256: str = ""
    output_preview: str = ""
    error: str = ""
    started_at: float = 0.0
    finished_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StepRecord":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


@dataclass
class RunManifest:
    run_id: str
    problem: str
    problem_sha256: str
    profile: str
    profile_sha256: str
    provider: str
    steps: list[str]
    git_sha: str = ""
    python_version: str = ""
    created_at: float = 0.0
    status: str = "created"          # created | running | completed | failed | budget_exceeded
    budget: BudgetConfig = field(default_factory=BudgetConfig)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["budget"] = self.budget.to_dict()
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RunManifest":
        d = dict(data)
        d["budget"] = BudgetConfig.from_dict(d.get("budget"))
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})
