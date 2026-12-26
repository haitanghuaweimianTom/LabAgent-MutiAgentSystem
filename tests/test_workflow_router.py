"""
Integration & Unit Tests for Unified Workflow Router (UnifiedWorkflowRouter)
============================================================================

Validates:
1. Intent classification via fast rule-based keywords and LLM fallback.
2. End-to-end execution with explicit workflow_type='mcm'.
3. End-to-end execution with explicit workflow_type='research'.
4. End-to-end execution with auto-detection workflow_type='auto'.
5. Standardized run directory packaging and run_manifest.json schema.
6. Synchronous execution wrapper (execute_sync) in sync & async contexts.
7. Resilience, graceful error recovery, and robust type normalization.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.llm.gateway import UnifiedLLMGateway, LLMResponse
from src.models.mathematical_ir import MathematicalIR, ObjectiveDef
from src.workflow.mcm_workflow import MCMWorkflowResult
from src.workflow.research_workflow import ResearchWorkflowResult, ResearchWorkflow
from src.workflow.router import (
    UnifiedWorkflowRouter,
    WorkflowType,
    UnifiedRunResult,
    normalize_workflow_type,
)


def make_dummy_mir(problem_id: str = "MCM_TEST") -> MathematicalIR:
    """Create a minimal valid MathematicalIR for mock test results."""
    return MathematicalIR(
        ir_version="2.0",
        problem_id=problem_id,
        problem_type="linear_programming",
        sets={},
        parameters={},
        variables={},
        objective=ObjectiveDef(sense="maximize", target="obj", expression="0", unit="count"),
        constraints=[],
        assumptions=[],
    )


# -----------------------------------------------------------------------------
# Fixtures
# -----------------------------------------------------------------------------

@pytest.fixture
def temp_run_dir(tmp_path: Path) -> Path:
    """Provide clean isolated directory for runs and artifacts."""
    run_dir = tmp_path / "test_runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


@pytest.fixture
def mock_gateway() -> UnifiedLLMGateway:
    """Mock LLM gateway returning predefined responses."""
    gateway = UnifiedLLMGateway()
    gateway.acall = AsyncMock()
    return gateway


# -----------------------------------------------------------------------------
# 1. Type Normalization Tests
# -----------------------------------------------------------------------------

def test_normalize_workflow_type():
    """Verify string variants normalize into correct WorkflowType enums."""
    assert normalize_workflow_type("mcm") == WorkflowType.MCM
    assert normalize_workflow_type("MCM") == WorkflowType.MCM
    assert normalize_workflow_type("math_modeling") == WorkflowType.MCM
    assert normalize_workflow_type("contest") == WorkflowType.MCM

    assert normalize_workflow_type("research") == WorkflowType.RESEARCH
    assert normalize_workflow_type("RESEARCH") == WorkflowType.RESEARCH
    assert normalize_workflow_type("academic") == WorkflowType.RESEARCH
    assert normalize_workflow_type("iclr") == WorkflowType.RESEARCH

    assert normalize_workflow_type("auto") == WorkflowType.AUTO
    assert normalize_workflow_type("AUTO") == WorkflowType.AUTO

    with pytest.raises(ValueError, match="Invalid workflow_type"):
        normalize_workflow_type("invalid_workflow")


# -----------------------------------------------------------------------------
# 2. Intent Classification Tests
# -----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_classify_intent_keyword_mcm(mock_gateway):
    """Rule-based keyword detection for MCM optimization scenarios."""
    router = UnifiedWorkflowRouter(gateway=mock_gateway)

    problem_mcm = (
        "某制造工厂需要对5台车床和3条产线进行作业排班与调度优化，"
        "建立线性规划LP模型以最小化总加工时间与生产成本，满足供需约束。"
    )
    result = await router.classify_intent(problem_mcm)
    assert result == WorkflowType.MCM
    # Rule engine made the decision; LLM shouldn't be called
    mock_gateway.acall.assert_not_called()


@pytest.mark.asyncio
async def test_classify_intent_keyword_research(mock_gateway):
    """Rule-based keyword detection for academic research / deep learning."""
    router = UnifiedWorkflowRouter(gateway=mock_gateway)

    problem_research = (
        "提出一种基于稀疏注意力的改进 Transformer 架构，"
        "并在 ICLR 2026 基准测试集上与 SOTA baseline 进行深度学习对比与消融实验。"
    )
    result = await router.classify_intent(problem_research)
    assert result == WorkflowType.RESEARCH
    mock_gateway.acall.assert_not_called()


@pytest.mark.asyncio
async def test_classify_intent_llm_fallback(mock_gateway):
    """Ambiguous or non-keyword problem triggers LLM semantic classification."""
    router = UnifiedWorkflowRouter(gateway=mock_gateway)

    # Completely generic problem with 0 keyword hits on both sides
    ambiguous_problem = "分析该复杂系统在动态网络拓扑环境下的涌现行为与相变规律。"

    # Case A: LLM says 'research'
    mock_gateway.acall.return_value = LLMResponse(
        content="research",
        model_name="mock-model",
        provider_name="mock",
    )
    res_a = await router.classify_intent(ambiguous_problem)
    assert res_a == WorkflowType.RESEARCH
    assert mock_gateway.acall.call_count == 1

    # Case B: LLM says 'mcm'
    mock_gateway.acall.reset_mock()
    mock_gateway.acall.return_value = LLMResponse(
        content="mcm",
        model_name="mock-model",
        provider_name="mock",
    )
    res_b = await router.classify_intent(ambiguous_problem)
    assert res_b == WorkflowType.MCM

    # Case C: LLM fails, falls back safely to MCM
    mock_gateway.acall.reset_mock()
    mock_gateway.acall.side_effect = RuntimeError("LLM API Timeout")
    res_c = await router.classify_intent(ambiguous_problem)
    assert res_c == WorkflowType.MCM


# -----------------------------------------------------------------------------
# 3. Explicit MCM Workflow Routing Tests
# -----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_execute_explicit_mcm(temp_run_dir, mock_gateway):
    """Verify explicit dispatch to MCM workflow and packaging of result."""
    mock_mcm = MagicMock()
    mock_mcm_result = MCMWorkflowResult(
        problem_id="MCM_TEST_01",
        mir=make_dummy_mir("MCM_TEST_01"),
        paper_md="# MCM Contest Paper\n\n## Abstract\nOptimal scheduling solution.",
        execution_output="Optimal solution found. Max residual: 0.0",
        metrics={"objective_value": 4250.0, "max_residual": 1e-7, "solver_status": "optimal"},
        is_feasible=True,
        solver_code="print('solver executed')",
        artifacts={"solver_py": "/tmp/solver.py"},
    )
    mock_mcm.run = AsyncMock(return_value=mock_mcm_result)

    router = UnifiedWorkflowRouter(
        gateway=mock_gateway,
        mcm_workflow=mock_mcm,
        base_runs_dir=temp_run_dir,
    )

    problem = "求解最优资源调度分配方案"
    run_dir = temp_run_dir / "mcm_run_01"

    result = await router.execute(
        problem=problem,
        workflow_type="mcm",
        session_id="sess_mcm_01",
        work_dir=run_dir,
    )

    # 1. Assert workflow was invoked properly
    mock_mcm.run.assert_awaited_once_with(
        problem_description=problem,
        session_id="sess_mcm_01",
    )

    # 2. Assert result contract
    assert isinstance(result, UnifiedRunResult)
    assert result.workflow_type == "mcm"
    assert result.run_id == "sess_mcm_01"
    assert result.success is True
    assert "Optimal scheduling solution" in result.paper_md
    assert result.metrics["objective_value"] == 4250.0

    # 3. Assert standardized artifacts on disk
    assert (run_dir / "paper.md").exists()
    assert (run_dir / "run_manifest.json").exists()
    assert "paper_md" in result.artifacts
    assert "run_manifest" in result.artifacts


# -----------------------------------------------------------------------------
# 4. Explicit Research Workflow Routing Tests
# -----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_execute_explicit_research(temp_run_dir, mock_gateway):
    """Verify explicit dispatch to Research workflow and result packaging."""
    mock_research = MagicMock()
    mock_research_result = ResearchWorkflowResult(
        problem_id="RES_ICLR_01",
        paper_md="# Sparse Attention Transformers\n\n## 1. Introduction\nNovel sparse mechanism.",
        metrics={"proposed_score": 0.915, "baseline_score": 0.840, "p_value": 0.001},
        artifacts={"ablations_json": "/tmp/ablations.json"},
        ablation_results={"w/o_sparse": {"score": 0.852}},
        success=True,
    )
    mock_research.run = AsyncMock(return_value=mock_research_result)

    router = UnifiedWorkflowRouter(
        gateway=mock_gateway,
        research_workflow=mock_research,
        base_runs_dir=temp_run_dir,
    )

    problem = "针对大语言模型长上下文稀疏注意力机制的研究与对比消融"
    run_dir = temp_run_dir / "research_run_01"

    result = await router.execute(
        problem=problem,
        workflow_type=WorkflowType.RESEARCH,
        session_id="sess_res_01",
        work_dir=run_dir,
    )

    # 1. Assert research workflow invoked
    mock_research.run.assert_awaited_once_with(
        problem_description=problem,
        session_id="sess_res_01",
    )

    # 2. Assert result structure
    assert result.workflow_type == "research"
    assert result.success is True
    assert result.metrics["proposed_score"] == 0.915
    assert "Sparse Attention Transformers" in result.paper_md

    # 3. Assert filesystem artifacts
    manifest_file = run_dir / "run_manifest.json"
    assert manifest_file.exists()
    manifest_data = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert manifest_data["workflow_type"] == "research"
    assert manifest_data["metrics"]["proposed_score"] == 0.915


# -----------------------------------------------------------------------------
# 5. Auto Routing End-to-End Execution
# -----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_execute_auto_routing(temp_run_dir, mock_gateway):
    """Verify automatic classification routes to correct workflow."""
    mock_mcm = MagicMock()
    mock_mcm.run = AsyncMock(return_value=MCMWorkflowResult(
        problem_id="AUTO_MCM",
        mir=make_dummy_mir("AUTO_MCM"),
        paper_md="# Auto MCM Paper",
        is_feasible=True,
    ))

    mock_research = MagicMock()
    mock_research.run = AsyncMock(return_value=ResearchWorkflowResult(
        problem_id="AUTO_RES",
        paper_md="# Auto Research Paper",
        success=True,
    ))

    router = UnifiedWorkflowRouter(
        gateway=mock_gateway,
        mcm_workflow=mock_mcm,
        research_workflow=mock_research,
        base_runs_dir=temp_run_dir,
    )

    # 1. Math Modeling Contest question
    mcm_q = "规划车辆运输路径以优化配送成本，建立运筹学方程"
    res_mcm = await router.execute(problem=mcm_q, workflow_type="auto")
    assert res_mcm.workflow_type == "mcm"
    assert mock_mcm.run.call_count == 1
    assert mock_research.run.call_count == 0

    # 2. Academic Research question
    res_q = "基于预训练 Transformer 模型的微调算法比较与消融分析"
    res_research = await router.execute(problem=res_q, workflow_type="auto")
    assert res_research.workflow_type == "research"
    assert mock_research.run.call_count == 1


# -----------------------------------------------------------------------------
# 6. Standardized Manifest and Directory Generation
# -----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_run_manifest_structure(temp_run_dir, mock_gateway):
    """Validate completeness and schema of run_manifest.json."""
    mock_mcm = MagicMock()
    mock_mcm.run = AsyncMock(return_value=MCMWorkflowResult(
        problem_id="MCM_SCHEMA_TEST",
        mir=make_dummy_mir("MCM_SCHEMA_TEST"),
        paper_md="# Complete Contest Paper",
        metrics={"max_residual": 1e-6, "objective": 100.0},
        artifacts={"raw_log": "/tmp/test.log"},
        is_feasible=True,
    ))

    router = UnifiedWorkflowRouter(
        gateway=mock_gateway,
        mcm_workflow=mock_mcm,
        base_runs_dir=temp_run_dir,
    )

    test_run_dir = temp_run_dir / "custom_manifest_test"
    result = await router.execute(
        problem="求解多目标优化约束问题",
        workflow_type="mcm",
        session_id="run_manifest_spec",
        work_dir=test_run_dir,
    )

    manifest_path = test_run_dir / "run_manifest.json"
    assert manifest_path.exists()

    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    # Check required fields in manifest
    assert manifest["run_id"] == "run_manifest_spec"
    assert manifest["session_id"] == "run_manifest_spec"
    assert manifest["workflow_type"] == "mcm"
    assert "求解多目标优化" in manifest["problem_preview"]
    assert "timestamp" in manifest
    assert manifest["success"] is True
    assert manifest["metrics"]["max_residual"] == 1e-6
    assert "paper_md" in manifest["artifacts"]
    assert "run_manifest" in manifest["artifacts"]


# -----------------------------------------------------------------------------
# 7. Synchronous Execution Wrapper (execute_sync)
# -----------------------------------------------------------------------------

def test_execute_sync_wrapper(temp_run_dir, mock_gateway):
    """Test execute_sync works synchronously in standard CLI context."""
    mock_mcm = MagicMock()
    mock_mcm.run = AsyncMock(return_value=MCMWorkflowResult(
        problem_id="SYNC_MCM",
        mir=make_dummy_mir("SYNC_MCM"),
        paper_md="# Sync Paper Content",
        is_feasible=True,
    ))

    router = UnifiedWorkflowRouter(
        gateway=mock_gateway,
        mcm_workflow=mock_mcm,
        base_runs_dir=temp_run_dir,
    )

    # Normal synchronous invocation
    result = router.execute_sync(
        problem="优化库存管理策略",
        workflow_type="mcm",
        session_id="sync_test_run",
        work_dir=temp_run_dir / "sync_run",
    )

    assert isinstance(result, UnifiedRunResult)
    assert result.workflow_type == "mcm"
    assert result.success is True
    assert "Sync Paper Content" in result.paper_md


@pytest.mark.asyncio
async def test_execute_sync_inside_running_loop(temp_run_dir, mock_gateway):
    """Test execute_sync called from inside an active async event loop (threadpool branch)."""
    mock_mcm = MagicMock()
    mock_mcm.run = AsyncMock(return_value=MCMWorkflowResult(
        problem_id="ASYNC_THREAD_MCM",
        mir=make_dummy_mir("ASYNC_THREAD_MCM"),
        paper_md="# Threadpool Paper",
        is_feasible=True,
    ))

    router = UnifiedWorkflowRouter(
        gateway=mock_gateway,
        mcm_workflow=mock_mcm,
        base_runs_dir=temp_run_dir,
    )

    # In async test fixture, loop is already running!
    result = router.execute_sync(
        problem="在线排队论模型优化求解",
        workflow_type="mcm",
        session_id="nested_sync_run",
        work_dir=temp_run_dir / "nested_run",
    )

    assert result.success is True
    assert result.run_id == "nested_sync_run"
    assert "Threadpool Paper" in result.paper_md


# -----------------------------------------------------------------------------
# 8. Error Resilience & Recovery Tests
# -----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_execute_workflow_exception_handling(temp_run_dir, mock_gateway):
    """Ensure unexpected workflow exceptions produce structured failure result and manifest."""
    failing_mcm = MagicMock()
    failing_mcm.run = AsyncMock(side_effect=RuntimeError("Solver sandbox exploded!"))

    router = UnifiedWorkflowRouter(
        gateway=mock_gateway,
        mcm_workflow=failing_mcm,
        base_runs_dir=temp_run_dir,
    )

    err_run_dir = temp_run_dir / "fail_run"
    result = await router.execute(
        problem="求解爆炸问题",
        workflow_type="mcm",
        session_id="fail_session",
        work_dir=err_run_dir,
    )

    assert result.success is False
    assert "Solver sandbox exploded" in result.error
    assert result.workflow_type == "mcm"

    # Manifest should still be generated with failure info for post-mortem debugging
    manifest_path = err_run_dir / "run_manifest.json"
    assert manifest_path.exists()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["success"] is False
    assert "Solver sandbox exploded" in manifest["error"]


# -----------------------------------------------------------------------------
# 9. Real ResearchWorkflow Integration Test
# -----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_research_workflow_integration(temp_run_dir):
    """End-to-end integration test with real ResearchWorkflow instance."""
    # Create gateway with mocked responses for hypothesis and paper assembly
    gateway = UnifiedLLMGateway()
    plan_json = json.dumps({
        "problem_id": "RES_INT_001",
        "title": "Novel Contrastive Representation Learning",
        "hypothesis": "Contrastive regularization improves OOD generalization.",
        "proposed_method": "Contrastive Feature Regularizer (CFR)",
        "baselines": ["ResNet", "ViT"],
        "ablation_variants": ["w/o CFR", "full model"],
        "evaluation_metrics": ["accuracy"],
    })

    paper_markdown = (
        "# Novel Contrastive Representation Learning\n\n"
        "## Abstract\nWe propose CFR.\n\n"
        "## 1. Introduction\nBackground on representation learning.\n\n"
        "## 4. Experimental Evaluation\nAchieves state-of-the-art results.\n"
    )

    async def mock_acall(system_prompt: str, user_prompt: str, session_id: str = None, **kwargs):
        if "research hypothesis" in system_prompt.lower() or "senior principal" in system_prompt.lower():
            return LLMResponse(content=plan_json, model_name="test", provider_name="mock")
        return LLMResponse(content=paper_markdown, model_name="test", provider_name="mock")

    gateway.acall = mock_acall

    research_wf = ResearchWorkflow(gateway=gateway, work_dir=temp_run_dir / "real_wf_test")
    router = UnifiedWorkflowRouter(gateway=gateway, research_workflow=research_wf, base_runs_dir=temp_run_dir)

    result = await router.execute(
        problem="深度学习多模态表征对齐与消融研究",
        workflow_type="research",
        session_id="real_res_run",
    )

    assert result.success is True
    assert result.workflow_type == "research"
    assert "Representation" in result.paper_md
    assert "Target Venue" in result.paper_md or "Abstract" in result.paper_md
    assert Path(result.artifacts["paper_md"]).exists()
    assert Path(result.artifacts["run_manifest"]).exists()


# -----------------------------------------------------------------------------
# 10. Real MCMWorkflow Integration Test via Router
# -----------------------------------------------------------------------------

VALID_LP_MIR_FIXTURE = {
    "ir_version": "2.0",
    "problem_id": "MCM_PROD_ROUTER_01",
    "problem_type": "linear_programming",
    "sets": {},
    "parameters": {
        "profit1": {"name": "profit1", "dim": [], "unit": "USD", "values": 40.0, "description": "Profit unit 1"},
        "profit2": {"name": "profit2", "dim": [], "unit": "USD", "values": 30.0, "description": "Profit unit 2"},
    },
    "variables": {
        "x1": {
            "name": "x1",
            "type": "continuous",
            "domain": [0.0, None],
            "unit": "count",
            "dim": [],
            "description": "Production of product 1",
        },
        "x2": {
            "name": "x2",
            "type": "continuous",
            "domain": [0.0, None],
            "unit": "count",
            "dim": [],
            "description": "Production of product 2",
        },
    },
    "objective": {
        "sense": "maximize",
        "target": "total_profit",
        "expression": "profit1 * x1 + profit2 * x2",
        "unit": "USD",
    },
    "constraints": [
        {
            "name": "labor_capacity",
            "expression": "x1 + 2 * x2 <= 100",
            "sense": "<=",
            "foreach": [],
            "rationale": "Machine labor hours",
        },
        {
            "name": "material_capacity",
            "expression": "2 * x1 + x2 <= 120",
            "sense": "<=",
            "foreach": [],
            "rationale": "Raw material stock",
        },
    ],
    "assumptions": ["Demand exceeds capacity"],
}


@pytest.mark.asyncio
async def test_mcm_workflow_real_integration(temp_run_dir):
    """End-to-end integration test with real MCMWorkflow invoked via UnifiedWorkflowRouter."""
    from src.workflow.mcm_workflow import MCMWorkflow

    gateway = UnifiedLLMGateway(default_provider="mock")
    gateway.set_mock_response(
        f"```json\n{json.dumps(VALID_LP_MIR_FIXTURE, indent=2)}\n```"
    )

    mcm_wf = MCMWorkflow(gateway=gateway, work_dir=temp_run_dir / "real_mcm_work")
    router = UnifiedWorkflowRouter(
        gateway=gateway,
        mcm_workflow=mcm_wf,
        base_runs_dir=temp_run_dir,
    )

    result = await router.execute(
        problem="工厂两款产品生产排程线性规划求解，最大化利润",
        workflow_type="mcm",
        session_id="real_mcm_run",
        work_dir=temp_run_dir / "real_mcm_run",
    )

    assert result.success is True
    assert result.workflow_type == "mcm"
    assert result.metrics["solver_status"] == "Optimal"
    assert result.metrics["feasibility_status"] == "feasible"
    assert "## 1. Summary / Abstract" in result.paper_md
    assert Path(result.artifacts["paper_md"]).exists()
    assert Path(result.artifacts["run_manifest"]).exists()

