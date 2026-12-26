"""
Unit Tests for SensitivityAnalyzerPlugin
========================================

Validates:
1. Automated sensitivity analysis on MathematicalIR (LP/MILP models).
2. Elasticity calculation and three-tier sensitivity classification:
   - Highly Sensitive (avg |E| >= 1.0)
   - Moderately Sensitive (0.2 <= avg |E| < 1.0)
   - Robust / Insensitive (avg |E| < 0.2)
3. Vector/matrix parameter perturbations (recursive scaling).
4. Custom fast evaluation function (eval_fn) and dictionary parameters.
5. Event bus integration:
   - step/end triggers sensitivity scan and emits sensitivity/result.
   - session/end persists sensitivity_analysis.json and sensitivity_report.md.
6. Markdown and LaTeX booktabs table generation with proper character escaping.
7. Edge cases: zero perturbation point, zero objective baseline, error handling.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
import pytest

# Ensure src is on sys.path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin.context import Context
from labagent_sensitivity_analyzer.plugin import (
    SensitivityAnalyzerPlugin,
    _classify_sensitivity,
    _latex_escape,
    _perturb_value,
)
from src.models.mathematical_ir import (
    ConstraintDef,
    MathematicalIR,
    ObjectiveDef,
    ParameterDef,
    VariableDef,
)


# -----------------------------------------------------------------------------
# Fixtures
# -----------------------------------------------------------------------------

@pytest.fixture
def simple_lp_mir() -> MathematicalIR:
    """A standard two-variable production LP model:

    max 10 * x1 + 20 * x2
    s.t. x1 + x2 <= cap (100)
         x1, x2 >= 0

    Optimal solution: x1 = 0, x2 = 100, objective = 2000.
    - Perturbing 'cap': objective moves proportionally (E = 1.0 -> Highly Sensitive).
    - Perturbing 'profit1' (10): x2 is still more profitable, objective unchanged (E = 0.0 -> Robust).
    """
    return MathematicalIR(
        problem_id="PROD_SENSITIVITY_01",
        problem_type="linear_programming",
        variables={
            "x1": VariableDef(name="x1", type="continuous", domain=(0.0, None)),
            "x2": VariableDef(name="x2", type="continuous", domain=(0.0, None)),
        },
        parameters={
            "profit1": ParameterDef(name="profit1", unit="USD/unit", values=10.0),
            "profit2": ParameterDef(name="profit2", unit="USD/unit", values=20.0),
            "cap": ParameterDef(name="cap", unit="hours", values=100.0),
        },
        objective=ObjectiveDef(
            sense="maximize",
            target="total_profit",
            expression="profit1 * x1 + profit2 * x2",
        ),
        constraints=[
            ConstraintDef(
                name="capacity_limit",
                expression="x1 + x2 <= cap",
                sense="<=",
            )
        ],
    )


# -----------------------------------------------------------------------------
# 1. Mathematical IR Sensitivity Analysis Tests
# -----------------------------------------------------------------------------

def test_mir_automated_sensitivity_analysis(simple_lp_mir: MathematicalIR):
    """Test automated perturbation analysis directly on a MathematicalIR instance."""
    plugin = SensitivityAnalyzerPlugin(perturbation_grid=[-0.20, -0.10, 0.0, 0.10, 0.20])
    res = plugin.run_sensitivity_analysis(mir=simple_lp_mir, param_names=["profit1", "cap"])

    assert res["status"] == "success"
    assert res["base_objective"] == pytest.approx(2000.0, rel=1e-4)

    params = res["parameters"]
    assert "profit1" in params
    assert "cap" in params

    # 'cap' is the binding constraint RHS: shifting cap by delta shifts obj by delta
    cap_result = params["cap"]
    assert cap_result["avg_elasticity"] == pytest.approx(1.0, rel=1e-3)
    assert cap_result["sensitivity_level"] == "Highly Sensitive"

    # 'profit1' is strictly suboptimal (profit1=10 < profit2=20 even after +20% -> 12)
    # Objective remains completely unchanged across [-20%, +20%]
    p1_result = params["profit1"]
    assert p1_result["avg_elasticity"] == pytest.approx(0.0, abs=1e-4)
    assert p1_result["sensitivity_level"] == "Robust / Insensitive"

    # Verify points structure
    assert len(cap_result["points"]) == 5
    zero_point = [pt for pt in cap_result["points"] if pt["perturbation"] == 0.0][0]
    assert zero_point["objective_value"] == pytest.approx(2000.0, rel=1e-4)
    assert zero_point["elasticity"] == 0.0

    pos_10 = [pt for pt in cap_result["points"] if pt["perturbation"] == 0.10][0]
    assert pos_10["objective_value"] == pytest.approx(2200.0, rel=1e-4)
    assert pos_10["rel_change_obj"] == pytest.approx(0.10, rel=1e-4)
    assert pos_10["elasticity"] == pytest.approx(1.0, rel=1e-4)


def test_mir_dict_and_json_string_input(simple_lp_mir: MathematicalIR):
    """Test that MIR supplied as dict or JSON string is seamlessly parsed and evaluated."""
    plugin = SensitivityAnalyzerPlugin(perturbation_grid=[-0.10, 0.0, 0.10])

    # 1. Dict input
    mir_dict = simple_lp_mir.to_dict()
    res_dict = plugin.run_sensitivity_analysis(mir=mir_dict, param_names=["cap"])
    assert res_dict["status"] == "success"
    assert res_dict["base_objective"] == pytest.approx(2000.0, rel=1e-4)

    # 2. JSON string input
    mir_json = simple_lp_mir.to_json()
    res_json = plugin.run_sensitivity_analysis(mir=mir_json, param_names=["cap"])
    assert res_json["status"] == "success"
    assert res_json["parameters"]["cap"]["avg_elasticity"] == pytest.approx(1.0, rel=1e-3)


# -----------------------------------------------------------------------------
# 2. Elasticity Calculation & Sensitivity Tier Classification
# -----------------------------------------------------------------------------

def test_sensitivity_tier_classification():
    """Verify three-tier classification boundaries."""
    assert _classify_sensitivity(1.5) == "Highly Sensitive"
    assert _classify_sensitivity(1.0) == "Highly Sensitive"
    assert _classify_sensitivity(0.99) == "Moderately Sensitive"
    assert _classify_sensitivity(0.20) == "Moderately Sensitive"
    assert _classify_sensitivity(0.19) == "Robust / Insensitive"
    assert _classify_sensitivity(0.0) == "Robust / Insensitive"


def test_fast_eval_fn_and_moderate_sensitivity():
    """Test fast evaluation function simulating a non-linear or sub-linear response."""
    plugin = SensitivityAnalyzerPlugin(perturbation_grid=[-0.20, -0.10, 0.0, 0.10, 0.20])

    # Model: Total Cost = demand * unit_cost + fixed_cost
    # With demand=100, unit_cost=5, fixed_cost=500 -> Total = 1000
    # A 10% increase in demand increases variable cost from 500 to 550 -> Total = 1050 (+5%)
    # Elasticity = 5% / 10% = 0.50 -> Moderately Sensitive
    params = {
        "demand": 100.0,
        "unit_cost": 5.0,
        "fixed_cost": 500.0,
    }

    def eval_cost(p: dict) -> float:
        return p["demand"] * p["unit_cost"] + p["fixed_cost"]

    res = plugin.run_sensitivity_analysis(
        parameters=params,
        eval_fn=eval_cost,
        param_names=["demand", "fixed_cost"],
    )

    demand_res = res["parameters"]["demand"]
    assert demand_res["avg_elasticity"] == pytest.approx(0.50, rel=1e-3)
    assert demand_res["sensitivity_level"] == "Moderately Sensitive"

    fixed_res = res["parameters"]["fixed_cost"]
    assert fixed_res["avg_elasticity"] == pytest.approx(0.50, rel=1e-3)
    assert fixed_res["sensitivity_level"] == "Moderately Sensitive"


# -----------------------------------------------------------------------------
# 3. Vector & Matrix Parameter Perturbations
# -----------------------------------------------------------------------------

def test_recursive_parameter_perturbation():
    """Verify scalar, list, and dict parameters scale accurately under perturbation."""
    # Scalar
    assert _perturb_value(100.0, 0.10) == pytest.approx(110.0)
    assert _perturb_value(100.0, -0.20) == pytest.approx(80.0)

    # 1D Vector
    vec = [10.0, 20.0, 30.0]
    p_vec = _perturb_value(vec, 0.10)
    assert p_vec == [pytest.approx(11.0), pytest.approx(22.0), pytest.approx(33.0)]

    # 2D Matrix
    matrix = [[1.0, 2.0], [3.0, 4.0]]
    p_mat = _perturb_value(matrix, -0.50)
    assert p_mat[0] == [pytest.approx(0.5), pytest.approx(1.0)]
    assert p_mat[1] == [pytest.approx(1.5), pytest.approx(2.0)]

    # Dict
    d = {"a": 50.0, "b": 100.0}
    p_dict = _perturb_value(d, 0.20)
    assert p_dict["a"] == pytest.approx(60.0)
    assert p_dict["b"] == pytest.approx(120.0)


# -----------------------------------------------------------------------------
# 4. Event Bus Integration (step/end & session/end)
# -----------------------------------------------------------------------------

def test_plugin_event_bus_step_and_session_end(tmp_path: Path, simple_lp_mir: MathematicalIR):
    """Test full event bus cycle:

    1. ctx.emit('step/end', payload) triggers sensitivity scan.
    2. 'sensitivity/result' event is received with valid tables and metrics.
    3. ctx.emit('session/end', payload) writes files to out_dir.
    """
    ctx = Context()
    plugin = SensitivityAnalyzerPlugin(out_dir=tmp_path)
    plugin.setup(ctx)

    results_emitted = []
    summaries_emitted = []

    ctx.on("sensitivity/result", lambda p: results_emitted.append(p))
    ctx.on("sensitivity/summary", lambda p: summaries_emitted.append(p))

    # Trigger step/end with MIR
    ctx.emit("step/end", {
        "step": "optimization",
        "run_id": "test_run_42",
        "mir": simple_lp_mir,
        "param_names": ["cap", "profit1"],
    })

    # Verify sensitivity/result event was emitted
    assert len(results_emitted) == 1
    event_payload = results_emitted[0]
    assert event_payload["run_id"] == "test_run_42"
    assert event_payload["status"] == "success"
    assert "parameters" in event_payload
    assert "summary_table_md" in event_payload
    assert "latex_table" in event_payload
    assert "narrative_md" in event_payload

    # Trigger session/end to persist artifacts
    ctx.emit("session/end", {"run_id": "test_run_42"})

    assert len(summaries_emitted) == 1
    json_file = tmp_path / "sensitivity_analysis.json"
    report_file = tmp_path / "sensitivity_report.md"

    assert json_file.exists(), "sensitivity_analysis.json must be created"
    assert report_file.exists(), "sensitivity_report.md must be created"

    # Verify JSON content
    with open(json_file, "r", encoding="utf-8") as f:
        data = json.load(f)
    assert data["run_id"] == "test_run_42"
    assert "cap" in data["parameters"]
    assert data["parameters"]["cap"]["avg_elasticity"] == pytest.approx(1.0, rel=1e-3)

    # Verify Markdown report content
    report_text = report_file.read_text(encoding="utf-8")
    assert "# Parameter Sensitivity and Robustness Analysis Report" in report_text
    assert "**Run ID**: `test_run_42`" in report_text
    assert "### 3. Summary Sensitivity Table" in report_text
    assert "```latex" in report_text
    assert "\\begin{table}" in report_text


# -----------------------------------------------------------------------------
# 5. Markdown, LaTeX & Narrative Deliverable Validation
# -----------------------------------------------------------------------------

def test_latex_and_markdown_formatting(simple_lp_mir: MathematicalIR):
    """Ensure LaTeX table escapes special characters and formats booktabs properly."""
    plugin = SensitivityAnalyzerPlugin()
    res = plugin.run_sensitivity_analysis(mir=simple_lp_mir, param_names=["cap", "profit1"])

    latex = res["latex_table"]
    # Verify booktabs structure
    assert r"\begin{table}[htbp]" in latex
    assert r"\toprule" in latex
    assert r"\midrule" in latex
    assert r"\bottomrule" in latex
    assert r"\end{table}" in latex
    assert r"\caption{Parameter Sensitivity and Elasticity Analysis}" in latex
    # Check escaped characters
    assert r"[-20\%, +20\%]" in latex or r"[-20\%, +20\%]" in latex

    # Markdown checks
    summary_md = res["summary_table_md"]
    assert "| Parameter | Base Value | Perturbation Range |" in summary_md
    assert "`cap`" in summary_md
    assert "**Highly Sensitive**" in summary_md
    assert "**Robust / Insensitive**" in summary_md

    detailed_md = res["detailed_table_md"]
    assert "| Parameter | Perturbation (" in detailed_md
    assert "-20.0%" in detailed_md
    assert "+20.0%" in detailed_md

    narrative = res["narrative_md"]
    assert "Robustness & Sensitivity Verification Summary" in narrative
    assert "Operational & Policy Implications" in narrative


def test_latex_escape_helper():
    """Verify LaTeX special character escaping."""
    assert _latex_escape("cost_per_item") == r"cost\_per\_item"
    assert _latex_escape("accuracy_100%") == r"accuracy\_100\%"
    assert _latex_escape("A & B # C") == r"A \& B \# C"


# -----------------------------------------------------------------------------
# 6. Edge Cases & Fault Tolerance
# -----------------------------------------------------------------------------

def test_error_handling_empty_params():
    """Ensure ValueError is raised when no parameters are provided."""
    plugin = SensitivityAnalyzerPlugin()
    with pytest.raises(ValueError, match="No parameters available"):
        plugin.run_sensitivity_analysis()


def test_eval_fn_exception_resilience():
    """Ensure that an exception in eval_fn for a specific point is captured cleanly."""
    plugin = SensitivityAnalyzerPlugin(perturbation_grid=[-0.10, 0.0, 0.10])

    def faulty_eval(p: dict) -> float:
        # Crash when perturbed negative
        if p["param"] < 100.0:
            raise ZeroDivisionError("Simulated division error")
        return p["param"] * 2.0

    res = plugin.run_sensitivity_analysis(
        parameters={"param": 100.0},
        eval_fn=faulty_eval,
    )

    pts = res["parameters"]["param"]["points"]
    # Point at -10% has param=90, which triggers the exception
    neg_pt = [pt for pt in pts if pt["perturbation"] == -0.10][0]
    assert neg_pt["objective_value"] is None
    assert "EvalError" in neg_pt["status"]

    # Other points should succeed
    pos_pt = [pt for pt in pts if pt["perturbation"] == 0.10][0]
    assert pos_pt["objective_value"] == pytest.approx(220.0)
    assert pos_pt["status"] == "Optimal"


def test_candidate_parameter_priority_selection():
    """Test automatic candidate ranking by priority keywords when param_names is omitted."""
    plugin = SensitivityAnalyzerPlugin(max_params=2)
    params = {
        "misc_index": 1.0,
        "total_demand": 500.0,
        "unit_cost": 25.0,
        "constant_offset": 10.0,
    }
    candidates = plugin._select_candidate_params(params)
    assert len(candidates) == 2
    # 'total_demand' and 'unit_cost' contain keywords ('demand', 'cost') and must be prioritized
    assert "total_demand" in candidates
    assert "unit_cost" in candidates


def test_zero_baseline_objective_handling():
    """Verify that a zero baseline objective (y0 = 0) does not raise ZeroDivisionError."""
    plugin = SensitivityAnalyzerPlugin(perturbation_grid=[-0.10, 0.0, 0.10])

    def zero_base_eval(p: dict) -> float:
        # At delta=0, param=100 -> returns 0.0
        return (p["param"] - 100.0) * 5.0

    res = plugin.run_sensitivity_analysis(
        parameters={"param": 100.0},
        eval_fn=zero_base_eval,
    )
    assert res["status"] == "success"
    assert res["base_objective"] == 0.0

    pts = res["parameters"]["param"]["points"]
    assert len(pts) == 3
    for pt in pts:
        assert pt["status"] == "Optimal"
        assert pt["elasticity"] is not None


def test_infeasible_perturbation_handling():
    """Verify that an infeasible perturbation point is safely captured without crashing."""
    plugin = SensitivityAnalyzerPlugin(perturbation_grid=[-0.20, 0.0, 0.50])

    # Tight equality constraint: x = 10, cost = x. If param shifts, say demand must equal 10
    mir = MathematicalIR(
        problem_id="INFEASIBLE_SENS_TEST",
        problem_type="linear_programming",
        variables={"x": VariableDef(name="x", type="continuous", domain=(0.0, 10.0))},
        parameters={"target_req": ParameterDef(name="target_req", values=10.0)},
        objective=ObjectiveDef(sense="minimize", target="c", expression="x"),
        constraints=[
            ConstraintDef(name="must_meet", expression="x >= target_req", sense=">=")
        ],
    )
    # At +50%, target_req = 15.0, but x's domain upper bound is 10.0 -> Infeasible!
    res = plugin.run_sensitivity_analysis(mir=mir, param_names=["target_req"])
    assert res["status"] == "success"

    pts = res["parameters"]["target_req"]["points"]
    infeas_pts = [p for p in pts if p["status"] == "Infeasible"]
    assert len(infeas_pts) == 1
    assert infeas_pts[0]["objective_value"] is None


def test_plugin_history_and_report_composition():
    """Verify history accumulation and build_report_md standalone formatting."""
    plugin = SensitivityAnalyzerPlugin()
    assert len(plugin.history) == 0

    res = plugin.run_sensitivity_analysis(
        parameters={"a": 10.0},
        eval_fn=lambda p: p["a"] * 3.0,
        run_id="run_1",
    )
    assert len(plugin.history) == 1
    assert plugin.last_result["run_id"] == "run_1"

    report_md = plugin.build_report_md()
    assert "# Parameter Sensitivity and Robustness Analysis Report" in report_md
    assert "**Run ID**: `run_1`" in report_md
    assert "\\begin{table}" in report_md

