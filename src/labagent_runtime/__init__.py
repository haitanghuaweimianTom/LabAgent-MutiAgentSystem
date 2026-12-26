"""Durable runtime control layer for the LabAgent pipeline.

Design: thin control over thick state (EMNLP 2026 AiScientist / File-as-Bus).
The plugin event bus remains the execution fabric; this package owns the
durable run manifest, artifact ledger, stage checkpoints, budget enforcement
and run reports so that a run is auditable, resumable and reproducible.
"""
from .models import BudgetConfig, RunManifest, StepRecord
from .session import BudgetExceeded, RuntimeSession, detect_git_sha, sha256_bytes, sha256_file

__all__ = ["BudgetConfig", "RunManifest", "StepRecord", "RuntimeSession",
           "detect_git_sha", "sha256_bytes", "sha256_file", "BudgetExceeded"]
