"""
Tests for Mathematical Intermediate Representation (MIR) and MIRVerifier
========================================================================

Verifies:
1. Valid LP and MILP model creation, serialization, and verification
2. SymPy symbol consistency audit (undeclared variable/parameter/set interception)
3. Expression mathematical syntax and bracket balance validation
4. Variable domain boundary checks (contradiction, binary range)
5. Pint dimensional consistency checks (unit mismatches, additive conflicts)
6. JSON serialization and deserialization roundtrip
"""

import json
from pathlib import Path
import pytest

from src.models.mathematical_ir import (
    MathematicalIR,
    VariableDef,
    ParameterDef,
    ConstraintDef,
    ObjectiveDef,
)
from src.models.mir_verifier import MIRVerifier, VerificationResult


# -----------------------------------------------------------------------------
# Fixtures
# -----------------------------------------------------------------------------

@pytest.fixture
def valid_lp_model() -> MathematicalIR:
    """Standard 2-variable production planning Linear Program."""
    return MathematicalIR(
        problem_id="PROD_PLAN_01",
        problem_type="linear_programming",
        variables={
            "x1": VariableDef(
                name="x1",
                type="continuous",
                domain=(0.0, None),
                unit="unit",
                description="Production quantity of product 1"
            ),
            "x2": VariableDef(
                name="x2",
                type="continuous",
                domain=(0.0, None),
                unit="unit",
                description="Production quantity of product 2"
            )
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
            unit="USD"
        ),
        constraints=[
            ConstraintDef(
                name="labor_constraint",
                expression="x1 + 2 * x2 <= 100",
                sense="<=",
                rationale="Machine hours limit"
            ),
            ConstraintDef(
                name="material_constraint",
                expression="2 * x1 + x2 <= 120",
                sense="<=",
                rationale="Raw material supply limit"
            )
        ],
        assumptions=["Demand is unlimited", "No defective products"]
    )


@pytest.fixture
def bike_sharing_milp_model() -> MathematicalIR:
    """The canonical Bike Sharing rebalancing model from system improvement plan."""
    return MathematicalIR(
        problem_id="MCM_2026_ProblemC",
        problem_type="mixed_integer_linear_programming",
        sets={
            "origins": ["Depot_1", "Depot_2"],
            "destinations": ["Station_A", "Station_B", "Station_C"]
        },
        parameters={
            "supply": ParameterDef(
                dim=["origins"],
                unit="count",
                values=[120, 180],
                description="Depot bike reserves"
            ),
            "demand": ParameterDef(
                dim=["destinations"],
                unit="count",
                values=[80, 110, 100],
                description="Station bike demand"
            ),
            "unit_cost": ParameterDef(
                dim=["origins", "destinations"],
                unit="USD / count",
                values=[[2.5, 3.1, 4.0], [1.8, 2.9, 3.5]],
                description="Transportation unit cost matrix"
            )
        },
        variables={
            "flow": VariableDef(
                dim=["origins", "destinations"],
                type="continuous",
                domain=(0.0, None),
                unit="count",
                description="Rebalancing flow between stations"
            )
        },
        objective=ObjectiveDef(
            sense="minimize",
            target="total_transportation_cost",
            unit="USD",
            expression="sum_{i in origins, j in destinations} (unit_cost[i,j] * flow[i,j])"
        ),
        constraints=[
            ConstraintDef(
                name="supply_limit",
                foreach=["origins"],
                expression="sum_{j in destinations} (flow[i,j]) <= supply[i]",
                sense="<=",
                rationale="Depot outflow cannot exceed inventory"
            ),
            ConstraintDef(
                name="demand_fulfillment",
                foreach=["destinations"],
                expression="sum_{i in origins} (flow[i,j]) >= demand[j]",
                sense=">=",
                rationale="Destination station demand must be met"
            )
        ],
        assumptions=[
            "Vehicle degradation during rebalancing is negligible",
            "Transport unit costs are strictly linear"
        ]
    )


# -----------------------------------------------------------------------------
# 1. Valid Model Creation and Verification Tests
# -----------------------------------------------------------------------------

def test_valid_lp_model_verification(valid_lp_model: MathematicalIR):
    verifier = MIRVerifier(check_units=True)
    result = verifier.verify(valid_lp_model)

    assert result.is_valid is True
    assert len(result.errors) == 0
    assert bool(result) is True
    assert result.symbolic_summary["problem_classification"] == "LP"
    assert result.symbolic_summary["is_linear"] is True
    assert result.symbolic_summary["num_variables"] == 2
    assert result.symbolic_summary["num_constraints"] == 2


def test_valid_milp_bike_sharing_verification(bike_sharing_milp_model: MathematicalIR):
    verifier = MIRVerifier(check_units=True)
    result = verifier.verify(bike_sharing_milp_model)

    assert result.is_valid is True
    assert len(result.errors) == 0
    assert result.symbolic_summary["problem_id"] == "MCM_2026_ProblemC"
    assert "origins" in result.symbolic_summary["declared_sets"]
    assert "destinations" in result.symbolic_summary["declared_sets"]
    assert "flow" in result.symbolic_summary["objective_symbols"]
    assert "unit_cost" in result.symbolic_summary["objective_symbols"]


# -----------------------------------------------------------------------------
# 2. SymPy Symbol Consistency & Undeclared Symbol Interception
# -----------------------------------------------------------------------------

def test_undeclared_symbol_in_constraint_intercepted(valid_lp_model: MathematicalIR):
    # Introduce undeclared variable 'unknown_var' into constraint
    valid_lp_model.constraints[0].expression = "x1 + 2 * x2 + unknown_var <= 100"

    verifier = MIRVerifier()
    result = verifier.verify(valid_lp_model)

    assert result.is_valid is False
    assert any("undeclared symbol 'unknown_var'" in e for e in result.errors)


def test_undeclared_symbol_in_objective_intercepted(valid_lp_model: MathematicalIR):
    # Introduce undeclared parameter 'phantom_cost'
    valid_lp_model.objective.expression = "profit1 * x1 + profit2 * x2 + phantom_cost"

    verifier = MIRVerifier()
    result = verifier.verify(valid_lp_model)

    assert result.is_valid is False
    assert any("undeclared symbol 'phantom_cost'" in e for e in result.errors)


def test_undeclared_set_in_summation_intercepted(bike_sharing_milp_model: MathematicalIR):
    # Reference undeclared set 'nonexistent_depots' in objective summation
    bike_sharing_milp_model.objective.expression = (
        "sum_{i in nonexistent_depots, j in destinations} (unit_cost[i,j] * flow[i,j])"
    )

    verifier = MIRVerifier()
    result = verifier.verify(bike_sharing_milp_model)

    assert result.is_valid is False
    assert any("undeclared set 'nonexistent_depots'" in e for e in result.errors)


def test_undeclared_set_in_foreach_intercepted(bike_sharing_milp_model: MathematicalIR):
    # Reference undeclared set 'clusters' in foreach
    bike_sharing_milp_model.constraints[0].foreach = ["clusters"]

    verifier = MIRVerifier()
    result = verifier.verify(bike_sharing_milp_model)

    assert result.is_valid is False
    assert any("references undeclared set 'clusters'" in e for e in result.errors)


def test_undeclared_set_in_variable_dim_intercepted(bike_sharing_milp_model: MathematicalIR):
    bike_sharing_milp_model.variables["flow"].dim = ["origins", "unknown_zone"]

    verifier = MIRVerifier()
    result = verifier.verify(bike_sharing_milp_model)

    assert result.is_valid is False
    assert any("references undeclared set 'unknown_zone'" in e for e in result.errors)


# -----------------------------------------------------------------------------
# 3. Mathematical Syntax and Bracket Balance Tests
# -----------------------------------------------------------------------------

def test_syntax_error_unbalanced_brackets_intercepted(valid_lp_model: MathematicalIR):
    valid_lp_model.constraints[0].expression = "(x1 + 2 * x2 <= 100"

    verifier = MIRVerifier()
    result = verifier.verify(valid_lp_model)

    assert result.is_valid is False
    assert any("Unclosed bracket" in e or "bracket" in e for e in result.errors)


def test_syntax_error_invalid_operators_intercepted(valid_lp_model: MathematicalIR):
    valid_lp_model.constraints[0].expression = "x1 + * 2 * x2 <= 100"

    verifier = MIRVerifier()
    result = verifier.verify(valid_lp_model)

    assert result.is_valid is False
    assert any("syntax" in e.lower() for e in result.errors)


# -----------------------------------------------------------------------------
# 4. Domain & Commonsense Bounds Tests
# -----------------------------------------------------------------------------

def test_domain_contradiction_lower_greater_than_upper(valid_lp_model: MathematicalIR):
    # Contradictory bounds: lower=100 > upper=50
    valid_lp_model.variables["x1"].domain = (100.0, 50.0)

    verifier = MIRVerifier()
    result = verifier.verify(valid_lp_model)

    assert result.is_valid is False
    assert any("domain conflict: lower bound (100.0) > upper bound (50.0)" in e for e in result.errors)


def test_binary_variable_invalid_domain_intercepted():
    model = MathematicalIR(
        problem_id="BIN_TEST",
        variables={
            "select": VariableDef(
                name="select",
                type="binary",
                domain=(2.0, 5.0)  # Binary must be within [0, 1]
            )
        },
        objective=ObjectiveDef(sense="maximize", target="obj", expression="select"),
        constraints=[]
    )

    verifier = MIRVerifier()
    result = verifier.verify(model)

    assert result.is_valid is False
    assert any("Binary variable 'select' has invalid lower bound (2.0)" in e for e in result.errors)


def test_binary_variable_default_domain():
    var = VariableDef(name="b", type="binary")
    model = MathematicalIR(
        problem_id="BIN_DEFAULT",
        variables={"b": var},
        objective=ObjectiveDef(sense="minimize", target="obj", expression="b")
    )
    # Binary variables automatically default to (0.0, 1.0)
    assert model.variables["b"].domain == (0.0, 1.0)


# -----------------------------------------------------------------------------
# 5. Pint Unit and Dimensionality Consistency Tests
# -----------------------------------------------------------------------------

def test_pint_constraint_unit_mismatch_intercepted():
    model = MathematicalIR(
        problem_id="UNIT_TEST_01",
        variables={
            "dist": VariableDef(name="dist", type="continuous", unit="meter", domain=(0.0, None)),
            "time": VariableDef(name="time", type="continuous", unit="second", domain=(0.0, None))
        },
        objective=ObjectiveDef(sense="minimize", target="min_dist", expression="dist", unit="meter"),
        constraints=[
            ConstraintDef(
                name="incompatible_dim_constraint",
                expression="dist <= time",  # meter vs second mismatch!
                sense="<="
            )
        ]
    )

    verifier = MIRVerifier(check_units=True)
    result = verifier.verify(model)

    assert result.is_valid is False
    assert any("dimensional mismatch" in e.lower() for e in result.errors)
    assert any("length" in e.lower() and "time" in e.lower() for e in result.errors)


def test_pint_additive_unit_mismatch_intercepted():
    model = MathematicalIR(
        problem_id="UNIT_TEST_02",
        variables={
            "dist": VariableDef(name="dist", type="continuous", unit="meter", domain=(0.0, None)),
            "time": VariableDef(name="time", type="continuous", unit="second", domain=(0.0, None))
        },
        objective=ObjectiveDef(
            sense="minimize",
            target="composite_obj",
            expression="dist + time",  # Cannot add meter and second!
            unit="meter"
        ),
        constraints=[]
    )

    verifier = MIRVerifier(check_units=True)
    result = verifier.verify(model)

    assert result.is_valid is False
    assert any("additive dimensional conflict" in e.lower() or "cannot convert" in e.lower() for e in result.errors)


def test_pint_objective_unit_mismatch_intercepted(valid_lp_model: MathematicalIR):
    # Objective produces USD, but declared unit is 'meter'
    valid_lp_model.objective.unit = "meter"

    verifier = MIRVerifier(check_units=True)
    result = verifier.verify(valid_lp_model)

    assert result.is_valid is False
    assert any("objective unit mismatch" in e.lower() for e in result.errors)


# -----------------------------------------------------------------------------
# 6. JSON & File Serialization Roundtrip Tests
# -----------------------------------------------------------------------------

def test_json_serialization_roundtrip(bike_sharing_milp_model: MathematicalIR):
    # Serialize to JSON string
    json_str = bike_sharing_milp_model.to_json()
    assert isinstance(json_str, str)

    # Deserialize back from JSON
    restored = MathematicalIR.from_json(json_str)

    assert restored.problem_id == bike_sharing_milp_model.problem_id
    assert restored.problem_type == bike_sharing_milp_model.problem_type
    assert set(restored.sets.keys()) == set(bike_sharing_milp_model.sets.keys())
    assert len(restored.constraints) == len(bike_sharing_milp_model.constraints)
    assert restored.objective.expression == bike_sharing_milp_model.objective.expression

    # Verify restored model passes verification
    verifier = MIRVerifier(check_units=True)
    result = verifier.verify(restored)
    assert result.is_valid is True


def test_file_serialization_roundtrip(valid_lp_model: MathematicalIR, tmp_path: Path):
    file_path = tmp_path / "model.json"
    valid_lp_model.save_json(file_path)

    assert file_path.exists()
    restored = MathematicalIR.from_file(file_path)

    assert restored.problem_id == valid_lp_model.problem_id
    assert "x1" in restored.variables
    assert restored.variables["x1"].domain == (0.0, None)

    verifier = MIRVerifier()
    assert verifier.verify(restored).is_valid is True


# -----------------------------------------------------------------------------
# 7. Parameter Dimension and Cardinality Consistency
# -----------------------------------------------------------------------------

def test_parameter_dimension_length_mismatch_intercepted(bike_sharing_milp_model: MathematicalIR):
    # 'origins' has 2 elements (Depot_1, Depot_2), but supply provides 3 values
    bike_sharing_milp_model.parameters["supply"].values = [120, 180, 200]

    verifier = MIRVerifier()
    result = verifier.verify(bike_sharing_milp_model)

    assert result.is_valid is False
    assert any("values length (3) does not match set 'origins' size (2)" in e for e in result.errors)


# -----------------------------------------------------------------------------
# 8. Linearity and Problem Classification
# -----------------------------------------------------------------------------

def test_nonlinear_problem_classification():
    nlp_model = MathematicalIR(
        problem_id="NLP_TEST",
        problem_type="nonlinear_programming",
        variables={
            "x": VariableDef(name="x", type="continuous", domain=(0.0, 10.0)),
            "y": VariableDef(name="y", type="continuous", domain=(0.0, 10.0))
        },
        objective=ObjectiveDef(
            sense="minimize",
            target="sphere",
            expression="x**2 + y**2"
        ),
        constraints=[
            ConstraintDef(name="circle_constraint", expression="x * y >= 5", sense=">=")
        ]
    )

    verifier = MIRVerifier()
    result = verifier.verify(nlp_model)

    assert result.is_valid is True
    assert result.symbolic_summary["is_linear"] is False
    assert result.symbolic_summary["problem_classification"] == "NLP"
