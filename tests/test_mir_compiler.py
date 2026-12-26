"""
Unit Tests for Mathematical IR Compiler (MIRCompiler)
=====================================================

Validates:
1. Standard LP model compilation and code structural integrity.
2. MILP (Bike Sharing rebalancing model) compilation and full subprocess execution:
   - returncode == 0
   - stdout contains solver_status: Optimal
   - stdout contains feasibility_status: feasible
   - stdout contains max_residual: 0.0
3. Nonlinear Programming (NLP) compilation with SciPy backend and subprocess execution.
4. Binary / Integer MILP (0-1 Knapsack) compilation and execution.
5. Infeasible LP handling with independent verification intercepting violation.
6. Auto-backend dispatch and invalid backend exception handling (ValueError).
7. Direct classmethod-style vs instance-style invocation.
"""

from __future__ import annotations

import subprocess
import sys
import pytest

from src.models.mathematical_ir import (
    MathematicalIR,
    VariableDef,
    ParameterDef,
    ConstraintDef,
    ObjectiveDef,
)
from src.models.mir_compiler import MIRCompiler


# -----------------------------------------------------------------------------
# Fixtures
# -----------------------------------------------------------------------------

@pytest.fixture
def standard_lp_model() -> MathematicalIR:
    """Standard 2-variable production planning LP."""
    return MathematicalIR(
        problem_id="PROD_PLAN_01",
        problem_type="linear_programming",
        variables={
            "x1": VariableDef(
                name="x1",
                type="continuous",
                domain=(0.0, None),
                unit="unit",
                description="Production quantity of product 1",
            ),
            "x2": VariableDef(
                name="x2",
                type="continuous",
                domain=(0.0, None),
                unit="unit",
                description="Production quantity of product 2",
            ),
        },
        parameters={
            "profit1": ParameterDef(name="profit1", unit="USD / unit", values=40.0),
            "profit2": ParameterDef(name="profit2", unit="USD / unit", values=30.0),
            "cap_hours": ParameterDef(name="cap_hours", unit="hour", values=120.0),
        },
        objective=ObjectiveDef(
            sense="maximize",
            target="total_profit",
            expression="profit1 * x1 + profit2 * x2",
            unit="USD",
        ),
        constraints=[
            ConstraintDef(
                name="labor_constraint",
                expression="x1 + 2 * x2 <= 100",
                sense="<=",
                rationale="Machine hours limit",
            ),
            ConstraintDef(
                name="material_constraint",
                expression="2 * x1 + x2 <= 120",
                sense="<=",
                rationale="Raw material supply limit",
            ),
        ],
        assumptions=["Demand is unlimited"],
    )


@pytest.fixture
def bike_sharing_milp_model() -> MathematicalIR:
    """Canonical Bike Sharing Rebalancing MILP model."""
    return MathematicalIR(
        problem_id="MCM_2026_ProblemC",
        problem_type="mixed_integer_linear_programming",
        sets={
            "origins": ["Depot_1", "Depot_2"],
            "destinations": ["Station_A", "Station_B", "Station_C"],
        },
        parameters={
            "supply": ParameterDef(
                dim=["origins"],
                unit="count",
                values=[120, 180],
                description="Depot bike reserves",
            ),
            "demand": ParameterDef(
                dim=["destinations"],
                unit="count",
                values=[80, 110, 100],
                description="Station bike demand",
            ),
            "unit_cost": ParameterDef(
                dim=["origins", "destinations"],
                unit="USD / count",
                values=[[2.5, 3.1, 4.0], [1.8, 2.9, 3.5]],
                description="Transportation unit cost matrix",
            ),
        },
        variables={
            "flow": VariableDef(
                dim=["origins", "destinations"],
                type="continuous",
                domain=(0.0, None),
                unit="count",
                description="Rebalancing flow between stations",
            )
        },
        objective=ObjectiveDef(
            sense="minimize",
            target="total_transportation_cost",
            unit="USD",
            expression="sum_{i in origins, j in destinations} (unit_cost[i,j] * flow[i,j])",
        ),
        constraints=[
            ConstraintDef(
                name="supply_limit",
                foreach=["origins"],
                expression="sum_{j in destinations} (flow[i,j]) <= supply[i]",
                sense="<=",
                rationale="Depot outflow cannot exceed inventory",
            ),
            ConstraintDef(
                name="demand_fulfillment",
                foreach=["destinations"],
                expression="sum_{i in origins} (flow[i,j]) >= demand[j]",
                sense=">=",
                rationale="Destination station demand must be met",
            ),
        ],
    )


@pytest.fixture
def nlp_sphere_model() -> MathematicalIR:
    """Nonlinear constrained sphere problem."""
    return MathematicalIR(
        problem_id="NLP_TEST",
        problem_type="nonlinear_programming",
        variables={
            "x": VariableDef(name="x", type="continuous", domain=(0.0, 10.0)),
            "y": VariableDef(name="y", type="continuous", domain=(0.0, 10.0)),
        },
        objective=ObjectiveDef(
            sense="minimize",
            target="sphere",
            expression="x**2 + y**2",
        ),
        constraints=[
            ConstraintDef(
                name="circle_constraint",
                expression="x * y >= 5",
                sense=">=",
            )
        ],
    )


@pytest.fixture
def knapsack_binary_model() -> MathematicalIR:
    """0-1 Knapsack optimization problem with binary decision variables."""
    return MathematicalIR(
        problem_id="KNAPSACK_01",
        problem_type="mixed_integer_linear_programming",
        variables={
            "x1": VariableDef(name="x1", type="binary", domain=(0.0, 1.0)),
            "x2": VariableDef(name="x2", type="binary", domain=(0.0, 1.0)),
            "x3": VariableDef(name="x3", type="binary", domain=(0.0, 1.0)),
        },
        parameters={
            "w1": ParameterDef(name="w1", values=2.0),
            "w2": ParameterDef(name="w2", values=3.0),
            "w3": ParameterDef(name="w3", values=4.0),
            "v1": ParameterDef(name="v1", values=3.0),
            "v2": ParameterDef(name="v2", values=4.0),
            "v3": ParameterDef(name="v3", values=5.0),
            "W": ParameterDef(name="W", values=5.0),
        },
        objective=ObjectiveDef(
            sense="maximize",
            target="total_value",
            expression="v1 * x1 + v2 * x2 + v3 * x3",
        ),
        constraints=[
            ConstraintDef(
                name="weight_capacity",
                expression="w1 * x1 + w2 * x2 + w3 * x3 <= W",
                sense="<=",
            )
        ],
    )


# -----------------------------------------------------------------------------
# 1. Standard LP Compilation and Code Structure Tests
# -----------------------------------------------------------------------------

def test_standard_lp_code_generation(standard_lp_model: MathematicalIR):
    compiler = MIRCompiler()
    code = compiler.compile(standard_lp_model, backend="auto")

    # Check import and solver setup
    assert "import pulp" in code
    assert "import numpy as np" in code
    assert 'prob = pulp.LpProblem("PROD_PLAN_01", pulp.LpMaximize)' in code

    # Check parameters and variables
    assert "profit1 = 40.0" in code
    assert "profit2 = 30.0" in code
    assert 'x1 = pulp.LpVariable("x1", lowBound=0.0, upBound=None, cat=pulp.LpContinuous)' in code
    assert 'x2 = pulp.LpVariable("x2", lowBound=0.0, upBound=None, cat=pulp.LpContinuous)' in code

    # Check objective and constraints
    assert "prob += (profit1 * x1 + profit2 * x2)" in code
    assert "prob += (x1 + 2 * x2 <= 100), \"labor_constraint\"" in code
    assert "prob += (2 * x1 + x2 <= 120), \"material_constraint\"" in code

    # Check independent verification
    assert "Independent Solution Verification" in code
    assert "solution_vars = {}" in code
    assert "solution_vars['x1'] = float(pulp.value(x1))" in code
    assert "max_residual = max(0.0, max_violation)" in code
    assert "feasibility_status = 'feasible' if max_residual <= 1e-5 else 'infeasible'" in code
    assert 'print(f\'solver_status: {solver_status}\')' in code
    assert 'print(f\'objective_value: {obj_val:.6f}\')' in code
    assert 'print(f\'max_residual: {max_residual:.6e}\')' in code
    assert 'print(f\'feasibility_status: {feasibility_status}\')' in code


def test_standard_lp_subprocess_execution(standard_lp_model: MathematicalIR):
    compiler = MIRCompiler()
    code = compiler.compile(standard_lp_model, backend="pulp")

    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, f"Execution failed with stderr:\n{proc.stderr}"

    stdout = proc.stdout
    assert "solver_status: Optimal" in stdout
    assert "feasibility_status: feasible" in stdout

    # Verify objective value 2666.666690
    assert "objective_value: 2666.6666" in stdout

    # Parse and verify max_residual is within numerical tolerance
    for line in stdout.splitlines():
        if line.startswith("max_residual:"):
            res_val = float(line.split(":", 1)[1].strip())
            assert res_val <= 1e-5


# -----------------------------------------------------------------------------
# 2. MILP Bike Sharing Compilation & Subprocess Execution Tests
# -----------------------------------------------------------------------------

def test_bike_sharing_milp_compilation_and_execution(bike_sharing_milp_model: MathematicalIR):
    compiler = MIRCompiler()
    code = compiler.compile(bike_sharing_milp_model, backend="auto")

    # Verify code elements
    assert "origins = ['Depot_1', 'Depot_2']" in code
    assert "destinations = ['Station_A', 'Station_B', 'Station_C']" in code
    assert "pulp.lpSum" in code
    assert "for i in origins:" in code
    assert "for j in destinations:" in code

    # Execute via subprocess
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, f"Execution failed:\n{proc.stderr}"

    stdout = proc.stdout
    assert "solver_status: Optimal" in stdout
    assert "feasibility_status: feasible" in stdout
    assert "max_residual: 0.0" in stdout
    assert "objective_value: 835.000000" in stdout


# -----------------------------------------------------------------------------
# 3. Binary Variable Knapsack Optimization Test
# -----------------------------------------------------------------------------

def test_binary_knapsack_milp_execution(knapsack_binary_model: MathematicalIR):
    compiler = MIRCompiler()
    code = compiler.compile(knapsack_binary_model, backend="pulp")

    assert "cat=pulp.LpBinary" in code

    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, f"Knapsack execution failed:\n{proc.stderr}"

    stdout = proc.stdout
    assert "solver_status: Optimal" in stdout
    assert "feasibility_status: feasible" in stdout
    # Optimal choice for weights (2,3,4) and values (3,4,5) with capacity 5 is items 1 & 2 (weight 5, value 7)
    assert "objective_value: 7.000000" in stdout


# -----------------------------------------------------------------------------
# 4. SciPy NLP Compilation & Subprocess Execution Test
# -----------------------------------------------------------------------------

def test_scipy_nlp_compilation_and_execution(nlp_sphere_model: MathematicalIR):
    compiler = MIRCompiler()
    # Problem type is "nonlinear_programming", auto must dispatch to SciPy
    code = compiler.compile(nlp_sphere_model, backend="auto")

    assert "import scipy.optimize" in code
    assert "scipy.optimize.minimize" in code
    assert "circle_constraint" in code

    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, f"SciPy NLP execution failed:\n{proc.stderr}"

    stdout = proc.stdout
    assert "solver_status: Optimal" in stdout
    assert "feasibility_status: feasible" in stdout
    # Minimum of x^2 + y^2 s.t. x*y >= 5 is at x=sqrt(5), y=sqrt(5) -> obj = 10.0
    assert "objective_value: 10.000000" in stdout


# -----------------------------------------------------------------------------
# 5. Infeasible LP Problem Test
# -----------------------------------------------------------------------------

def test_infeasible_lp_independent_verification_intercept():
    """Ensure that an infeasible model does not crash and reports infeasible."""
    infeasible_model = MathematicalIR(
        problem_id="INFEASIBLE_LP",
        problem_type="linear_programming",
        variables={
            "x": VariableDef(name="x", type="continuous", domain=(0.0, 10.0)),
        },
        objective=ObjectiveDef(sense="minimize", target="min_x", expression="x"),
        constraints=[
            ConstraintDef(name="lower_bound", expression="x >= 5", sense=">="),
            ConstraintDef(name="upper_bound", expression="x <= 3", sense="<="),
        ],
    )

    compiler = MIRCompiler()
    code = compiler.compile(infeasible_model, backend="pulp")

    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert proc.returncode == 0, f"Process crashed on infeasible model:\n{proc.stderr}"

    stdout = proc.stdout
    assert "feasibility_status: infeasible" in stdout
    # CBC reports Infeasible
    assert "solver_status: Infeasible" in stdout or "solver_status: Not Solved" in stdout


# -----------------------------------------------------------------------------
# 6. Backend Routing and Error Handling Tests
# -----------------------------------------------------------------------------

def test_unsupported_backend_raises_value_error(standard_lp_model: MathematicalIR):
    compiler = MIRCompiler()
    with pytest.raises(ValueError, match="Unsupported backend 'gurobi'"):
        compiler.compile(standard_lp_model, backend="gurobi")

    with pytest.raises(ValueError, match="Unsupported backend 'cplex'"):
        compiler.compile(standard_lp_model, backend="cplex")

    with pytest.raises(ValueError, match="Unsupported backend 'invalid'"):
        compiler.compile(standard_lp_model, backend="invalid")


def test_classmethod_style_invocation(standard_lp_model: MathematicalIR):
    # Both MIRCompiler().compile(...) and MIRCompiler.compile(...) should succeed
    code1 = MIRCompiler().compile(standard_lp_model)
    code2 = MIRCompiler.compile(standard_lp_model)

    assert len(code1) > 0
    assert code1 == code2
