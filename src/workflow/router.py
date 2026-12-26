"""
Dual-Core Workflow Unified Router & Execution Engine (UnifiedWorkflowRouter)
============================================================================

Unified top-level routing and execution facade for MathModel-MultiAgentSystem.
Coordinates between:
1. MCMWorkflow: Dedicated Mathematical Modeling Contest Workflow (MCM/ICM, LP/MILP, SymPy/Pint verifications)
2. ResearchWorkflow: Academic Frontier Scientific Research Workflow (CCF-A / ICLR / NeurIPS, baselines, ablations)

Capabilities:
- Dynamic Workflow Routing: Rule-based fast keyword classification + LLM semantic intent fallback
- Standardized Run Packaging: Standard run directories at `experiments/runs/{run_id}/` with `run_manifest.json`
- Strongly-Typed Unified Result: UnifiedRunResult across all workflows
- Synchronous & Asynchronous APIs: `execute(...)` and `execute_sync(...)` for Web UI, API, and CLI
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import os
import re
import sys
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from pydantic import BaseModel, Field

from src.llm.gateway import UnifiedLLMGateway, LLMResponse

logger = logging.getLogger(__name__)


# ============================================================================
# 1. Enums and Data Models
# ============================================================================

class WorkflowType(str, Enum):
    """Supported workflow types."""
    MCM = "mcm"
    RESEARCH = "research"
    AUTO = "auto"


class UnifiedRunResult(BaseModel):
    """
    Standardized result contract returned by UnifiedWorkflowRouter.
    """
    run_id: str = Field(description="Unique experiment/run identifier")
    workflow_type: str = Field(description="Resolved and executed workflow type ('mcm' or 'research')")
    paper_md: str = Field(default="", description="Generated Markdown paper content")
    artifacts: Dict[str, str] = Field(
        default_factory=dict,
        description="Dictionary mapping artifact names to filesystem paths"
    )
    metrics: Dict[str, Any] = Field(
        default_factory=dict,
        description="Quantitative solver or experimental evaluation metrics"
    )
    success: bool = Field(
        default=True,
        description="Whether the workflow execution completed successfully"
    )
    error: Optional[str] = Field(
        default=None,
        description="Diagnostic error message if workflow failed"
    )
    run_dir: Optional[str] = Field(
        default=None,
        description="Standardized filesystem directory for this run"
    )

    def to_dict(self) -> Dict[str, Any]:
        """Convert result object to dictionary."""
        return self.model_dump()


def normalize_workflow_type(value: Union[str, WorkflowType]) -> WorkflowType:
    """Normalize string input into a valid WorkflowType enum."""
    if isinstance(value, WorkflowType):
        return value
    val = str(value).strip().lower()
    if val in ("mcm", "math_modeling", "contest", "modeling"):
        return WorkflowType.MCM
    elif val in ("research", "academic", "paper", "scientific", "iclr", "neurips"):
        return WorkflowType.RESEARCH
    elif val in ("auto", "automatic", "classify"):
        return WorkflowType.AUTO
    else:
        raise ValueError(
            f"Invalid workflow_type '{value}'. Expected one of: 'mcm', 'research', 'auto'."
        )


# ============================================================================
# 2. Intent Classification Keywords & Prompts
# ============================================================================

MCM_KEYWORDS = [
    "优化", "调度", "规划", "求解", "方程", "mcm", "icm", "美赛", "数模",
    "数学建模", "目标函数", "约束条件", "运筹", "lp", "milp", "线性规划",
    "整数规划", "非线性规划", "排班", "路径规划", "供需", "物资分配",
    "最大化", "最小化", "成本最小", "收益最大", "capacity", "knapsack", "vrp"
]

RESEARCH_KEYWORDS = [
    "深度学习", "算法比较", "消融", "文献", "iclr", "neurips", "icml",
    "cvpr", "aaai", "kdd", "基准测试", "benchmark", "sota", "transformer",
    "预训练", "微调", "fine-tuning", "backbone", "ablation", "baseline",
    "学术科研", "前沿研究", "对比实验", "无监督", "自监督", "representation learning",
    "神经网络", "因果网络", "因果表征", "时空网络", "时空交互", "时间序列", "时序预测",
    "时序建模", "表征学习", "图神经网络", "gnn", "cnn", "rnn", "lstm", "diffusion",
    "扩散模型", "特征工程", "表示学习", "损失函数", "模型设计"
]

_INTENT_CLASSIFICATION_SYSTEM_PROMPT = """You are an expert AI task router for an advanced modeling & research system.
Analyze the user's problem statement and determine whether it should be routed to:
- 'mcm': Mathematical Modeling Competition (e.g., Operations Research, LP/MILP/NLP mathematical optimization, equations, logistics/supply chain, scheduling, MCM/ICM contests)
- 'research': Academic Scientific Research (e.g., Deep learning architectures, causal representation networks, time-series forecasting, benchmark comparisons, ablation studies, literature exploration, ICLR/NeurIPS CCF-A research)

Your decision must be STRICTLY either 'mcm' or 'research'.
Output ONLY the lowercase word without punctuation or explanation.
"""


# ============================================================================
# 3. UnifiedWorkflowRouter Engine
# ============================================================================

class UnifiedWorkflowRouter:
    """
    Unified Workflow Router & Execution Engine.
    Dispatches tasks to MCMWorkflow or ResearchWorkflow and unifies results.
    """

    def __init__(
        self,
        gateway: Optional[UnifiedLLMGateway] = None,
        mcm_workflow: Optional[Any] = None,
        research_workflow: Optional[Any] = None,
        base_runs_dir: Optional[Path | str] = None,
    ):
        """
        Initialize the unified workflow router.

        Args:
            gateway: UnifiedLLMGateway instance for multi-provider LLM invocations.
            mcm_workflow: Pre-instantiated MCMWorkflow instance (or mock).
            research_workflow: Pre-instantiated ResearchWorkflow instance (or mock).
            base_runs_dir: Base directory for storing experiment runs (default: experiments/runs).
        """
        self.gateway = gateway or UnifiedLLMGateway()
        self._mcm_workflow = mcm_workflow
        self._research_workflow = research_workflow
        self.base_runs_dir = Path(base_runs_dir) if base_runs_dir else Path("experiments/runs")

    # ------------------------------------------------------------------------
    # Workflow Accessors (Lazy Initialization)
    # ------------------------------------------------------------------------
    def get_mcm_workflow(self, work_dir: Optional[Path] = None) -> Any:
        """Get or lazily initialize MCMWorkflow."""
        if self._mcm_workflow is not None:
            return self._mcm_workflow
        from src.workflow.mcm_workflow import MCMWorkflow
        target_dir = work_dir or (self.base_runs_dir / "mcm_shared")
        return MCMWorkflow(gateway=self.gateway, work_dir=target_dir)

    def get_research_workflow(self, work_dir: Optional[Path] = None) -> Any:
        """Get or lazily initialize ResearchWorkflow."""
        if self._research_workflow is not None:
            return self._research_workflow
        from src.workflow.research_workflow import ResearchWorkflow
        target_dir = work_dir or (self.base_runs_dir / "research_shared")
        return ResearchWorkflow(gateway=self.gateway, work_dir=target_dir)

    # ------------------------------------------------------------------------
    # Intent Classification
    # ------------------------------------------------------------------------
    async def classify_intent(self, problem: str, session_id: Optional[str] = None) -> WorkflowType:
        """
        Classify problem statement into 'mcm' or 'research' using:
        1. Fast rule-based keyword matching.
        2. LLM semantic classification fallback.
        """
        problem_lower = problem.lower()

        # Step 1: Calculate keyword occurrence frequencies
        mcm_hits = sum(1 for kw in MCM_KEYWORDS if kw in problem_lower)
        research_hits = sum(1 for kw in RESEARCH_KEYWORDS if kw in problem_lower)

        logger.debug(f"Keyword intent scoring: MCM={mcm_hits}, Research={research_hits}")

        # If one category has a clear majority, route immediately without LLM latency
        if mcm_hits > research_hits and mcm_hits > 0:
            return WorkflowType.MCM
        elif research_hits > mcm_hits and research_hits > 0:
            return WorkflowType.RESEARCH

        # Step 2: Fallback to LLM semantic classification
        logger.info("Rule-based classification tied or ambiguous; invoking LLM classifier...")
        try:
            response: LLMResponse = await self.gateway.acall(
                system_prompt=_INTENT_CLASSIFICATION_SYSTEM_PROMPT,
                user_prompt=f"Problem Statement:\n{problem}\n\nTask: Output 'mcm' or 'research'.",
                session_id=session_id or "intent_classification",
            )
            llm_text = response.content.strip().lower()
            if "research" in llm_text:
                return WorkflowType.RESEARCH
            elif "mcm" in llm_text:
                return WorkflowType.MCM
            else:
                logger.warning(f"Unrecognized LLM classification output: '{llm_text}', defaulting to MCM")
                return WorkflowType.MCM
        except Exception as exc:
            logger.warning(f"LLM intent classification failed: {exc}. Defaulting to MCM.")
            return WorkflowType.MCM

    # ------------------------------------------------------------------------
    # Core Asynchronous Execution Dispatcher
    # ------------------------------------------------------------------------
    async def execute(
        self,
        problem: str,
        workflow_type: Union[str, WorkflowType] = WorkflowType.AUTO,
        session_id: Optional[str] = None,
        work_dir: Optional[Path | str] = None,
        on_step: Optional[Callable[[int, str, float, str], Any]] = None,
    ) -> UnifiedRunResult:
        """
        Dispatch and execute the problem on the appropriate workflow pipeline.

        Args:
            problem: Problem statement or research question.
            workflow_type: "mcm", "research", or "auto" (default: "auto").
            session_id: Optional tracking identifier for session isolation.
            work_dir: Optional dedicated directory for execution artifacts.
            on_step: Optional progress callback for stage-by-stage real-time updates.

        Returns:
            UnifiedRunResult containing paper, artifacts, metrics, and execution status.
        """
        normalized_type = normalize_workflow_type(workflow_type)
        sid = session_id or f"run_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        run_id = sid

        # Determine effective workflow type
        if normalized_type == WorkflowType.AUTO:
            effective_type = await self.classify_intent(problem, session_id=sid)
            logger.info(f"Auto-classification resolved problem to: '{effective_type.value}'")
        else:
            effective_type = normalized_type

        # Prepare standardized run directory
        if work_dir:
            run_dir = Path(work_dir)
        else:
            run_dir = self.base_runs_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)

        logger.info(f"Starting unified execution. Run ID: {run_id}, Type: {effective_type.value}, Dir: {run_dir}")

        start_time = datetime.now(timezone.utc)
        artifacts: Dict[str, str] = {}
        metrics: Dict[str, Any] = {}
        paper_md: str = ""
        success: bool = True
        error_msg: Optional[str] = None

        try:
            run_kwargs: Dict[str, Any] = {
                "problem_description": problem,
                "session_id": sid,
            }
            if on_step is not None:
                run_kwargs["on_step"] = on_step

            if effective_type == WorkflowType.MCM:
                # ------------------------------------------------------------
                # MCM Contest Workflow
                # ------------------------------------------------------------
                workflow = self.get_mcm_workflow(work_dir=run_dir)
                if hasattr(workflow, "work_dir"):
                    workflow.work_dir = run_dir

                mcm_res = await workflow.run(**run_kwargs)

                paper_md = getattr(mcm_res, "paper_md", "")
                metrics = getattr(mcm_res, "metrics", {})
                raw_artifacts = getattr(mcm_res, "artifacts", {})
                artifacts.update(raw_artifacts)

                # Determine success: consider solver feasibility or successful paper generation
                is_feasible = getattr(mcm_res, "is_feasible", False)
                success = is_feasible or bool(paper_md)

            elif effective_type == WorkflowType.RESEARCH:
                # ------------------------------------------------------------
                # Academic Research Workflow
                # ------------------------------------------------------------
                workflow = self.get_research_workflow(work_dir=run_dir)
                if hasattr(workflow, "work_dir"):
                    workflow.work_dir = run_dir

                res_res = await workflow.run(**run_kwargs)

                paper_md = getattr(res_res, "paper_md", "")
                metrics = getattr(res_res, "metrics", {})
                raw_artifacts = getattr(res_res, "artifacts", {})
                artifacts.update(raw_artifacts)
                success = getattr(res_res, "success", True) and bool(paper_md)

            else:
                raise ValueError(f"Unsupported resolved workflow type: {effective_type}")

        except Exception as exc:
            logger.error(f"Execution failed during {effective_type.value} workflow: {exc}", exc_info=True)
            success = False
            error_msg = str(exc)

        # --------------------------------------------------------------------
        # Standardized Run Packaging: Save paper.md and run_manifest.json
        # --------------------------------------------------------------------
        paper_path = run_dir / "paper.md"
        if paper_md:
            paper_path.write_text(paper_md, encoding="utf-8")
            artifacts["paper_md"] = str(paper_path.resolve())

        # Build and write run_manifest.json
        manifest_path = run_dir / "run_manifest.json"
        artifacts["run_manifest"] = str(manifest_path.resolve())

        manifest = {
            "run_id": run_id,
            "session_id": sid,
            "workflow_type": effective_type.value,
            "problem_preview": problem[:300] + ("..." if len(problem) > 300 else ""),
            "timestamp": start_time.isoformat(),
            "success": success,
            "error": error_msg,
            "metrics": metrics,
            "artifacts": artifacts,
        }
        manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

        logger.info(f"Unified execution complete. Success={success}, Artifacts={len(artifacts)}")

        return UnifiedRunResult(
            run_id=run_id,
            workflow_type=effective_type.value,
            paper_md=paper_md,
            artifacts=artifacts,
            metrics=metrics,
            success=success,
            error=error_msg,
            run_dir=str(run_dir.resolve()),
        )

    # ------------------------------------------------------------------------
    # Synchronous Execution Wrapper (CLI & Script Friendly)
    # ------------------------------------------------------------------------
    def execute_sync(
        self,
        problem: str,
        workflow_type: Union[str, WorkflowType] = WorkflowType.AUTO,
        session_id: Optional[str] = None,
        work_dir: Optional[Path | str] = None,
    ) -> UnifiedRunResult:
        """
        Synchronous wrapper for execute(...) method.
        Safe for execution inside CLI scripts as well as nested event loop environments.
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            # Already inside an active event loop: dispatch into ThreadPoolExecutor to prevent blocking
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(
                    asyncio.run,
                    self.execute(
                        problem=problem,
                        workflow_type=workflow_type,
                        session_id=session_id,
                        work_dir=work_dir,
                    )
                )
                return future.result()
        else:
            return asyncio.run(
                self.execute(
                    problem=problem,
                    workflow_type=workflow_type,
                    session_id=session_id,
                    work_dir=work_dir,
                )
            )
