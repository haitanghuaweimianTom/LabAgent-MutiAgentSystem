"""
Unit Tests for MCM/ICM Dedicated Mathematical Modeling Workflow (MCMWorkflow)
=============================================================================

Validates:
1. End-to-end execution in mock LLM mode with standard LP/MILP problem.
2. Formal verification gate & self-healing retry on initial MIR validation failure.
3. Subprocess code execution with independent residual checking embedded in paper.
4. Robust JSON extraction across markdown-wrapped and verbose LLM outputs.
5. Runtime execution healing when initial model constraints are infeasible.
6. Artifact persistence integrity across customized work directories.
"""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from src.llm.gateway import UnifiedLLMGateway, LLMResponse
from src.models.mathematical_ir import MathematicalIR
from src.workflow.mcm_workflow import (
    MCMWorkflow,
    MCMWorkflowResult,
    _extract_json_from_text,
    _parse_solver_metrics,
)


# -----------------------------------------------------------------------------
# Test Fixtures & Mock Payloads
# -----------------------------------------------------------------------------

VALID_LP_MIR_DICT = {
    "ir_version": "2.0",
    "problem_id": "MCM_PROD_PLAN_01",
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
            "rationale": "Available machine labor hours",
        },
        {
            "name": "material_capacity",
            "expression": "2 * x1 + x2 <= 120",
            "sense": "<=",
            "foreach": [],
            "rationale": "Available raw material stock",
        },
    ],
    "assumptions": [
        "Product demand exceeds maximum capacity",
        "Production yields are continuous and deterministic",
    ],
}

INVALID_BOUNDS_MIR_DICT = {
    "ir_version": "2.0",
    "problem_id": "MCM_INVALID_01",
    "problem_type": "linear_programming",
    "sets": {},
    "parameters": {},
    "variables": {
        "x1": {
            "name": "x1",
            "type": "continuous",
            "domain": [100.0, 10.0],  # Lower bound > upper bound!
            "unit": "count",
            "dim": [],
            "description": "Faulty production bound",
        }
    },
    "objective": {
        "sense": "maximize",
        "target": "faulty_obj",
        "expression": "x1",
        "unit": "USD",
    },
    "constraints": [
        {
            "name": "c1",
            "expression": "x1 <= 50",
            "sense": "<=",
            "foreach": [],
            "rationale": "test",
        }
    ],
    "assumptions": [],
}

INFEASIBLE_MIR_DICT = {
    "ir_version": "2.0",
    "problem_id": "MCM_INFEASIBLE_01",
    "problem_type": "linear_programming",
    "sets": {},
    "parameters": {},
    "variables": {
        "x": {
            "name": "x",
            "type": "continuous",
            "domain": [0.0, None],
            "unit": "count",
            "dim": [],
            "description": "Variable x",
        }
    },
    "objective": {
        "sense": "minimize",
        "target": "obj",
        "expression": "x",
        "unit": "USD",
    },
    "constraints": [
        {
            "name": "c_lower",
            "expression": "x >= 100",
            "sense": ">=",
            "foreach": [],
            "rationale": "Must be at least 100",
        },
        {
            "name": "c_upper",
            "expression": "x <= 50",
            "sense": "<=",
            "foreach": [],
            "rationale": "Cannot exceed 50 (infeasible)",
        },
    ],
    "assumptions": [],
}

BIKE_SHARING_MILP_DICT = {
    "ir_version": "2.0",
    "problem_id": "MCM_2026_ProblemC",
    "problem_type": "mixed_integer_linear_programming",
    "sets": {
        "origins": ["Depot_1", "Depot_2"],
        "destinations": ["Station_A", "Station_B", "Station_C"],
    },
    "parameters": {
        "supply": {
            "name": "supply",
            "dim": ["origins"],
            "unit": "count",
            "values": [120, 180],
            "description": "Depot bike reserves",
        },
        "demand": {
            "name": "demand",
            "dim": ["destinations"],
            "unit": "count",
            "values": [80, 110, 100],
            "description": "Station bike demand",
        },
        "unit_cost": {
            "name": "unit_cost",
            "dim": ["origins", "destinations"],
            "unit": "USD / count",
            "values": [[2.5, 3.1, 4.0], [1.8, 2.9, 3.5]],
            "description": "Transportation unit cost matrix",
        },
    },
    "variables": {
        "flow": {
            "name": "flow",
            "dim": ["origins", "destinations"],
            "type": "continuous",
            "domain": [0.0, None],
            "unit": "count",
            "description": "Rebalancing flow between stations",
        }
    },
    "objective": {
        "sense": "minimize",
        "target": "total_transportation_cost",
        "unit": "USD",
        "expression": "sum_{i in origins, j in destinations} (unit_cost[i,j] * flow[i,j])",
    },
    "constraints": [
        {
            "name": "supply_limit",
            "foreach": ["origins"],
            "expression": "sum_{j in destinations} (flow[i,j]) <= supply[i]",
            "sense": "<=",
            "rationale": "Cannot exceed depot bike reserve",
        },
        {
            "name": "demand_satisfaction",
            "foreach": ["destinations"],
            "expression": "sum_{i in origins} (flow[i,j]) >= demand[j]",
            "sense": ">=",
            "rationale": "Station demand must be fulfilled",
        },
    ],
    "assumptions": [
        "Depot reserves strictly satisfy or exceed aggregate demand",
        "Linear transport costs without congestion surcharges",
    ],
}


# -----------------------------------------------------------------------------
# Unit Tests
# -----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_mcm_workflow_e2e_mock(tmp_path: Path):
    """
    Test 1: Full end-to-end execution of MCMWorkflow in mock mode.
    Verifies MIR generation, formal verification, code compilation,
    isolated execution, independent residual verification, paper assembly, and persistence.
    """
    gateway = UnifiedLLMGateway(default_provider="mock")
    # Set mock response with valid MIR JSON wrapped in markdown
    gateway.set_mock_response(
        f"```json\n{json.dumps(VALID_LP_MIR_DICT, indent=2)}\n```"
    )

    workflow = MCMWorkflow(
        gateway=gateway,
        work_dir=tmp_path / "mcm_run",
    )

    problem_text = "A factory produces two products x1 and x2 to maximize total profit."
    result: MCMWorkflowResult = await workflow.run(
        problem_description=problem_text,
        session_id="test_mcm_e2e",
    )

    # 1. Assert result structure
    assert isinstance(result, MCMWorkflowResult)
    assert result.problem_id == "MCM_PROD_PLAN_01"
    assert result.is_feasible is True
    assert result.metrics["solver_status"] == "Optimal"
    assert result.metrics["feasibility_status"] == "feasible"
    assert float(result.metrics["max_residual"]) <= 1e-5
    # Objective value for this LP is 2666.666667
    assert abs(float(result.metrics["objective_value"]) - 2666.666667) < 1e-2

    # 2. Assert Contest Paper Markdown structure (all 5 core sections)
    paper = result.paper_md
    assert "## 1. Summary / Abstract" in paper
    assert "## 2. Problem Analysis & Key Assumptions" in paper
    assert "## 3. Mathematical Model Formulation" in paper
    assert "## 4. Computational Solution & Residual Verification" in paper
    assert "## 5. Sensitivity Analysis & Decision Recommendations" in paper

    # Check that independent residual verification table is embedded
    assert "Independent Max Residual" in paper
    assert "Zero Blind Trust" in paper
    assert "labor_capacity" in paper
    assert "material_capacity" in paper
    assert "total_profit" in paper

    # 3. Assert on-disk artifact persistence
    artifacts = result.artifacts
    assert Path(artifacts["mir_model"]).exists()
    assert Path(artifacts["solver_code"]).exists()
    assert Path(artifacts["paper_md"]).exists()
    assert Path(artifacts["execution_result"]).exists()

    # Verify mir_model.json can be loaded back
    loaded_mir = MathematicalIR.from_file(artifacts["mir_model"])
    assert loaded_mir.problem_id == "MCM_PROD_PLAN_01"

    # Verify execution_result.json content
    with open(artifacts["execution_result"], "r", encoding="utf-8") as f:
        exec_json = json.load(f)
    assert exec_json["problem_id"] == "MCM_PROD_PLAN_01"
    assert exec_json["metrics"]["solver_status"] == "Optimal"
    assert exec_json["is_feasible"] is True


@pytest.mark.asyncio
async def test_mcm_workflow_mir_self_healing(tmp_path: Path):
    """
    Test 2: Verifies that formal verification failures trigger the Self-Healing Gate
    and successfully recover to a valid model.
    """
    gateway = UnifiedLLMGateway(default_provider="mock")

    # Sequence of mock responses:
    # 1st call (formulation): Returns invalid bounds (lb=100 > ub=10)
    # 2nd call (healing): Returns corrected valid MIR
    # Subsequent calls (paper generation): return analysis
    call_count = 0

    def mock_responder(system_prompt: str, user_prompt: str) -> str:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            # Initial formulation returns faulty MIR
            return json.dumps(INVALID_BOUNDS_MIR_DICT)
        elif call_count == 2:
            # Self-healing response: returns repaired valid MIR
            repaired = dict(VALID_LP_MIR_DICT)
            repaired["problem_id"] = "MCM_HEALED_01"
            return json.dumps(repaired)
        else:
            return "## Summary\nSuccessfully solved.\n## Analysis\nSound formulation.\n## Recommendations\nDeploy solution."

    gateway.set_mock_response(mock_responder)

    workflow = MCMWorkflow(
        gateway=gateway,
        work_dir=tmp_path / "mcm_healing",
        max_healing_retries=2,
    )

    result = await workflow.run("Faulty problem requiring self-healing.")

    assert result.is_feasible is True
    assert result.problem_id == "MCM_HEALED_01"
    assert result.history_iterations >= 2
    assert call_count >= 2


@pytest.mark.asyncio
async def test_mcm_workflow_execution_healing(tmp_path: Path):
    """
    Test 3: Verifies that solver execution infeasibility triggers the execution healing gate
    and recovers to a feasible model.
    """
    gateway = UnifiedLLMGateway(default_provider="mock")
    call_count = 0

    def mock_responder(system_prompt: str, user_prompt: str) -> str:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            # Returns infeasible model (x >= 100 and x <= 50)
            return json.dumps(INFEASIBLE_MIR_DICT)
        elif "optimization solver failed" in user_prompt or "adjust the constraints" in user_prompt:
            # Execution healing: return feasible model
            fixed = dict(VALID_LP_MIR_DICT)
            fixed["problem_id"] = "MCM_EXEC_HEALED_01"
            return json.dumps(fixed)
        else:
            return "## Summary\nHealed successfully."

    gateway.set_mock_response(mock_responder)

    workflow = MCMWorkflow(
        gateway=gateway,
        work_dir=tmp_path / "mcm_exec_heal",
        max_execution_retries=1,
    )

    result = await workflow.run("Infeasible problem to test runtime healing.")

    assert result.is_feasible is True
    assert result.problem_id == "MCM_EXEC_HEALED_01"
    assert result.metrics["solver_status"] == "Optimal"
    assert result.metrics["feasibility_status"] == "feasible"


def test_json_extraction_robustness():
    """
    Test 4: Robustness of _extract_json_from_text with various LLM text decorations.
    """
    # 1. Standard markdown codeblock
    md_text = f"Here is the MIR model:\n```json\n{json.dumps(VALID_LP_MIR_DICT)}\n```\nHope this helps!"
    data1 = _extract_json_from_text(md_text)
    assert data1["problem_id"] == "MCM_PROD_PLAN_01"

    # 2. Codeblock without 'json' tag
    plain_block = f"```\n{json.dumps(VALID_LP_MIR_DICT)}\n```"
    data2 = _extract_json_from_text(plain_block)
    assert data2["problem_id"] == "MCM_PROD_PLAN_01"

    # 3. Direct JSON with conversational text
    conv_text = f"Sure! I formulated the model:\n{json.dumps(VALID_LP_MIR_DICT)}\nEnd of message."
    data3 = _extract_json_from_text(conv_text)
    assert data3["problem_id"] == "MCM_PROD_PLAN_01"

    # 4. Invalid text raises ValueError
    with pytest.raises(ValueError):
        _extract_json_from_text("This text contains no curly braces or JSON at all.")


def test_solver_metrics_parsing():
    """
    Test 5: Extraction of solver metrics from solver stdout.
    """
    sample_stdout = (
        "Welcome to PuLP!\n"
        "solver_status: Optimal\n"
        "objective_value: 1234.560000\n"
        "max_residual: 0.000000e+00\n"
        "feasibility_status: feasible\n"
        "Finished execution.\n"
    )
    metrics = _parse_solver_metrics(sample_stdout)
    assert metrics["solver_status"] == "Optimal"
    assert metrics["objective_value"] == 1234.56
    assert metrics["max_residual"] == 0.0
    assert metrics["feasibility_status"] == "feasible"


@pytest.mark.asyncio
async def test_mcm_workflow_milp_multidimensional(tmp_path: Path):
    """
    Test 6: Multi-dimensional set and tensor parameter indexing (Bike Sharing Rebalancing).
    Verifies that PuLP solves 2D matrix indexed flow variables and paper correctly renders sets & matrices.
    """
    gateway = UnifiedLLMGateway(default_provider="mock")
    gateway.set_mock_response(json.dumps(BIKE_SHARING_MILP_DICT))

    workflow = MCMWorkflow(
        gateway=gateway,
        work_dir=tmp_path / "bike_sharing",
    )

    result = await workflow.run("Rebalance bikes between depots and stations.")

    assert result.is_feasible is True
    assert result.problem_id == "MCM_2026_ProblemC"
    assert result.metrics["solver_status"] == "Optimal"
    assert result.metrics["max_residual"] <= 1e-5
    # Expected cost for this network flow is 835.0
    assert abs(float(result.metrics["objective_value"]) - 835.0) < 1e-2

    # Check paper formulation section renders sets and matrix dimensions
    assert "origins, destinations" in result.paper_md
    assert "supply_limit" in result.paper_md
    assert "demand_satisfaction" in result.paper_md


@pytest.mark.asyncio
async def test_mcm_workflow_healing_exhaustion(tmp_path: Path):
    """
    Test 7: When formal errors persist beyond max_healing_retries, the workflow terminates
    and reports verification errors.
    """
    gateway = UnifiedLLMGateway(default_provider="mock")
    # Always returns invalid bounds
    gateway.set_mock_response(json.dumps(INVALID_BOUNDS_MIR_DICT))

    workflow = MCMWorkflow(
        gateway=gateway,
        work_dir=tmp_path / "mcm_exhaustion",
        max_healing_retries=1,
    )

    result = await workflow.run("Persistently faulty model.")
    # Verification errors should be preserved in result
    assert len(result.verification_errors) > 0
    assert any("domain conflict" in err for err in result.verification_errors)

