"""
Unit tests for PeerDebriefer (Agent-as-Peer-Debriefer, EMNLP 2026)
================================================================

Verifies:
1. Data models: DebriefingAction, PerspectiveType, ReflectionMemo, DebriefingCritique, DebriefingReport
2. Persistence & serialization of ReflectionMemo and DebriefingReport (JSON save/load, dict)
3. Three orthogonal peer critiques generation: Theory-Driven, Data-Driven, Applied
4. Atomic debriefing actions (Keep, Rename, Reassign, Merge, Split, Modify) parsing and execution
5. Defensibility Notes generation (anticipatory defense for academic writing)
6. PeerDebrieferCoordinator in mock mode and with UnifiedLLMGateway mock responses
7. End-to-end plan refinement with mathematical variables, assumptions, and constraints
"""

import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from src.workflow.peer_debriefer import (
    DebriefingAction,
    PerspectiveType,
    ReflectionMemo,
    DebriefingCritique,
    DebriefingReport,
    PeerDebrieferCoordinator,
)
from src.models.mathematical_ir import (
    MathematicalIR,
    VariableDef,
    ParameterDef,
    ConstraintDef,
    ObjectiveDef,
)


# -----------------------------------------------------------------------------
# Fixtures
# -----------------------------------------------------------------------------

@pytest.fixture
def sample_plan_dict():
    """Standard optimization modeling plan in dictionary format."""
    return {
        "problem_id": "SUPPLY_CHAIN_OPT_01",
        "problem_type": "mixed_integer_linear_programming",
        "stage_name": "modeling",
        "variables": {
            "x1": {
                "name": "x1",
                "type": "continuous",
                "domain": [0.0, None],
                "unit": "ton",
                "description": "Output quantity",
            },
            "y": {
                "name": "y",
                "type": "binary",
                "domain": [0.0, 1.0],
                "unit": "flag",
                "description": "Facility open indicator",
            },
        },
        "parameters": {
            "unit_cost": {
                "name": "unit_cost",
                "values": 25.0,
                "unit": "USD / ton",
            },
            "fixed_cost": {
                "name": "fixed_cost",
                "values": 500.0,
                "unit": "USD",
            },
        },
        "objective": {
            "sense": "minimize",
            "target": "total_cost",
            "expression": "unit_cost * x1 + fixed_cost * y",
            "unit": "USD",
        },
        "constraints": [
            {
                "name": "capacity_constraint",
                "expression": "x1 - 1000 * y <= 0",
                "sense": "<=",
                "rationale": "Production must not exceed capacity if facility is open",
            },
            {
                "name": "demand_satisfaction",
                "expression": "x1 >= 200",
                "sense": ">=",
                "rationale": "Meet minimum customer demand",
            },
        ],
        "assumptions": [
            "Demand is unlimited across the entire time horizon",
            "Linear cost structure without economies of scale",
            "Zero defect rate and 100% equipment availability",
            "Market short-term prices are constant",
        ],
    }


@pytest.fixture
def sample_mir_model() -> MathematicalIR:
    """Standard MathematicalIR model instance."""
    return MathematicalIR(
        problem_id="PROD_PLAN_02",
        problem_type="linear_programming",
        variables={
            "x1": VariableDef(
                name="x1",
                type="continuous",
                domain=(0.0, None),
                unit="unit",
                description="Production of product 1",
            ),
            "x2": VariableDef(
                name="x2",
                type="continuous",
                domain=(0.0, None),
                unit="unit",
                description="Production of product 2",
            ),
        },
        parameters={
            "profit1": ParameterDef(name="profit1", unit="USD / unit", values=40.0),
            "profit2": ParameterDef(name="profit2", unit="USD / unit", values=30.0),
        },
        objective=ObjectiveDef(
            sense="maximize",
            target="total_profit",
            expression="profit1 * x1 + profit2 * x2",
            unit="USD",
        ),
        constraints=[
            ConstraintDef(
                name="labor_limit",
                expression="x1 + 2 * x2 <= 100",
                sense="<=",
                rationale="Total labor hours",
            ),
        ],
        assumptions=[
            "Market capacity is unlimited",
            "Constant raw material availability",
        ],
    )


# -----------------------------------------------------------------------------
# 1. Data Models and Enum Parsing Tests
# -----------------------------------------------------------------------------

def test_enums_parsing_and_normalization():
    """Verify DebriefingAction and PerspectiveType parse case-insensitively and gracefully."""
    # DebriefingAction
    assert DebriefingAction("keep") == DebriefingAction.KEEP
    assert DebriefingAction("KEEP") == DebriefingAction.KEEP
    assert DebriefingAction("Rename") == DebriefingAction.RENAME
    assert DebriefingAction("reassign") == DebriefingAction.REASSIGN
    assert DebriefingAction("merge") == DebriefingAction.MERGE
    assert DebriefingAction("split") == DebriefingAction.SPLIT
    assert DebriefingAction("modify") == DebriefingAction.MODIFY

    # PerspectiveType
    assert PerspectiveType("theory_driven") == PerspectiveType.THEORY_DRIVEN
    assert PerspectiveType("Theory-Driven") == PerspectiveType.THEORY_DRIVEN
    assert PerspectiveType("DATA_DRIVEN") == PerspectiveType.DATA_DRIVEN
    assert PerspectiveType("applied") == PerspectiveType.APPLIED


def test_reflection_memo_creation_and_persistence(tmp_path: Path):
    """Verify ReflectionMemo creation, serialization, disk saving and loading."""
    memo = ReflectionMemo(
        stage_name="mathematical_modeling",
        self_explanation="Selected MILP to ensure global optimality and certificate of infeasibility.",
        uncertain_assumptions=[
            "Assuming stationary deterministic demand rate",
            "Assuming instantaneous replenishment with zero lead time",
        ],
        discarded_alternatives=[
            "Discarded deep RL agent due to lack of strict constraint adherence guarantees",
            "Discarded simulated annealing due to non-reproducibility and heuristic bounds",
        ],
    )

    assert memo.stage_name == "mathematical_modeling"
    assert len(memo.uncertain_assumptions) == 2
    assert len(memo.discarded_alternatives) == 2

    # Serialization to dict & json
    memo_dict = memo.to_dict()
    assert memo_dict["stage_name"] == "mathematical_modeling"

    json_str = memo.to_json()
    assert "Selected MILP" in json_str

    # Disk persistence
    save_file = tmp_path / "test_memo.json"
    memo.save(save_file)
    assert save_file.exists()

    loaded_memo = ReflectionMemo.load(save_file)
    assert loaded_memo.stage_name == memo.stage_name
    assert loaded_memo.uncertain_assumptions == memo.uncertain_assumptions
    assert loaded_memo.discarded_alternatives == memo.discarded_alternatives


def test_debriefing_critique_validation():
    """Verify DebriefingCritique field validators and fallback behavior."""
    critique = DebriefingCritique(
        perspective="theory_driven",
        action="RENAME",
        target_element="x1",
        rationale="Single letter variable name is vague and lacks physical units.",
        suggested_modification="x1 -> x_production_ton",
        severity="CRITICAL",
    )
    assert critique.perspective == PerspectiveType.THEORY_DRIVEN
    assert critique.action == DebriefingAction.RENAME
    assert critique.severity == "critical"
    assert critique.target_element == "x1"


def test_debriefing_report_persistence_and_queries(tmp_path: Path):
    """Verify DebriefingReport queries by perspective, action, severity, and disk roundtrip."""
    memo = ReflectionMemo(
        stage_name="modeling",
        self_explanation="Standard LP",
        uncertain_assumptions=["Unbounded demand"],
    )
    critique1 = DebriefingCritique(
        perspective=PerspectiveType.THEORY_DRIVEN,
        action=DebriefingAction.SPLIT,
        target_element="Demand is unlimited",
        rationale="Unbounded assumption violates compactness.",
        suggested_modification="Split into base demand and surge capacity",
        severity="critical",
    )
    critique2 = DebriefingCritique(
        perspective=PerspectiveType.DATA_DRIVEN,
        action=DebriefingAction.RENAME,
        target_element="x1",
        rationale="Vague symbol",
        suggested_modification="x1 -> x1_prod",
        severity="minor",
    )
    critique3 = DebriefingCritique(
        perspective=PerspectiveType.APPLIED,
        action=DebriefingAction.KEEP,
        target_element="capacity_constraint",
        rationale="Linear constraint is computationally lightweight",
        severity="minor",
    )

    report = DebriefingReport(
        memo=memo,
        critiques=[critique1, critique2, critique3],
        consensus_modifications=["Restructure unbounded demand assumption"],
        defensibility_notes=["[Defense against Theory Peer]: Clarify local linearization"],
    )

    assert len(report.get_critiques_by_perspective(PerspectiveType.THEORY_DRIVEN)) == 1
    assert len(report.get_critiques_by_perspective("data_driven")) == 1
    assert len(report.get_critiques_by_action(DebriefingAction.RENAME)) == 1
    assert len(report.get_critical_critiques()) == 1

    # Save and Load
    report_file = tmp_path / "debrief_report.json"
    report.save(report_file)
    assert report_file.exists()

    loaded_report = DebriefingReport.load(report_file)
    assert len(loaded_report.critiques) == 3
    assert loaded_report.consensus_modifications == report.consensus_modifications
    assert loaded_report.defensibility_notes == report.defensibility_notes


# -----------------------------------------------------------------------------
# 2. Coordinator Debriefing Workflow (Mock & Heuristic Mode)
# -----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_coordinator_debrief_in_mock_mode(sample_plan_dict):
    """Verify PeerDebrieferCoordinator runs concurrent 3-perspective debriefing in mock mode."""
    coordinator = PeerDebrieferCoordinator(gateway=None, mock_mode=True)

    # Do not pass memo; coordinator should auto-generate ReflectionMemo
    report = await coordinator.debrief(sample_plan_dict)

    # 1. Check auto-generated ReflectionMemo
    assert report.memo is not None
    assert isinstance(report.memo, ReflectionMemo)
    assert report.memo.self_explanation
    assert len(report.memo.discarded_alternatives) >= 1

    # 2. Check 3-perspective critiques presence
    perspectives_present = {c.perspective for c in report.critiques}
    assert PerspectiveType.THEORY_DRIVEN in perspectives_present
    assert PerspectiveType.DATA_DRIVEN in perspectives_present
    assert PerspectiveType.APPLIED in perspectives_present

    # 3. Check consensus modifications
    assert len(report.consensus_modifications) >= 1

    # 4. Check Defensibility Notes
    assert len(report.defensibility_notes) >= 1
    # Check that defensive notes follow academic writing standard
    theory_defense = any("Theory" in note for note in report.defensibility_notes)
    assert theory_defense


@pytest.mark.asyncio
async def test_coordinator_debrief_with_mir_model(sample_mir_model):
    """Verify coordinator accepts MathematicalIR instance directly."""
    coordinator = PeerDebrieferCoordinator(mock_mode=True)
    report = await coordinator.debrief(sample_mir_model)

    assert report.memo is not None
    assert len(report.critiques) >= 3
    # Theory critique should inspect unbounded demand assumption
    theory_critiques = report.get_critiques_by_perspective(PerspectiveType.THEORY_DRIVEN)
    assert any(c.target_element == "Market capacity is unlimited" for c in theory_critiques)


# -----------------------------------------------------------------------------
# 3. Coordinator with LLM Gateway (Async Mock)
# -----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_coordinator_debrief_with_llm_gateway(sample_plan_dict):
    """Verify coordinator properly calls LLM gateway across 3 perspectives when provided."""
    mock_gateway = AsyncMock()

    # Define mock response payload for peer calls
    theory_response_json = json.dumps([
        {
            "perspective": "theory_driven",
            "action": "split",
            "target_element": "Demand is unlimited",
            "rationale": "Infinite demand violates compact set assumptions.",
            "suggested_modification": "Split into baseline and surge demand with finite cap",
            "severity": "critical",
        }
    ])
    data_response_json = json.dumps([
        {
            "perspective": "data_driven",
            "action": "modify",
            "target_element": "Zero defect rate",
            "rationale": "Empirical data shows defect rate is 1.5%.",
            "suggested_modification": "Introduce error tolerance parameter epsilon <= 0.02",
            "severity": "major",
        }
    ])
    applied_response_json = json.dumps([
        {
            "perspective": "applied",
            "action": "reassign",
            "target_element": "x1",
            "rationale": "Continuous variable causes fraction issue in production batching.",
            "suggested_modification": "Reassign x1 to integer variable",
            "severity": "minor",
        }
    ])

    memo_response_json = json.dumps({
        "stage_name": "modeling",
        "self_explanation": "Custom user self explanation via LLM",
        "uncertain_assumptions": ["Demand is unlimited"],
        "discarded_alternatives": ["Discarded reinforcement learning"],
    })

    # Dispatch responses according to prompt content
    async def mock_acall(system_prompt: str, user_prompt: str, **kwargs):
        resp = AsyncMock()
        if "反思备忘录" in system_prompt:
            resp.content = memo_response_json
        elif "理论驱动质询智能体" in system_prompt:
            resp.content = theory_response_json
        elif "数据驱动质询智能体" in system_prompt:
            resp.content = data_response_json
        elif "应用实操质询智能体" in system_prompt:
            resp.content = applied_response_json
        else:
            resp.content = "[]"
        return resp

    mock_gateway.acall.side_effect = mock_acall

    coordinator = PeerDebrieferCoordinator(gateway=mock_gateway, mock_mode=False)
    report = await coordinator.debrief(sample_plan_dict)

    assert mock_gateway.acall.call_count >= 4  # 1 for memo + 3 for perspectives
    assert report.memo.self_explanation == "Custom user self explanation via LLM"
    assert len(report.critiques) == 3

    critique_perspectives = {c.perspective for c in report.critiques}
    assert critique_perspectives == {
        PerspectiveType.THEORY_DRIVEN,
        PerspectiveType.DATA_DRIVEN,
        PerspectiveType.APPLIED,
    }


# -----------------------------------------------------------------------------
# 4. Atomic Operations Execution & Plan Refinement (apply_refinement)
# -----------------------------------------------------------------------------

def test_apply_refinement_atomic_actions(sample_plan_dict):
    """
    Verify apply_refinement safely executes the 5+1 atomic operations:
    Keep, Rename, Reassign, Merge, Split, Modify.
    """
    coordinator = PeerDebrieferCoordinator(mock_mode=True)

    memo = ReflectionMemo(
        stage_name="modeling",
        self_explanation="Initial model",
        uncertain_assumptions=[],
    )

    critiques = [
        # 1. RENAME: Rename x1 to x_prod, cascade to constraints and objective
        DebriefingCritique(
            perspective=PerspectiveType.THEORY_DRIVEN,
            action=DebriefingAction.RENAME,
            target_element="x1",
            rationale="Vague name",
            suggested_modification="x1 -> x_prod",
            severity="minor",
        ),
        # 2. REASSIGN: Reassign y type from binary to integer, or x1 domain
        DebriefingCritique(
            perspective=PerspectiveType.APPLIED,
            action=DebriefingAction.REASSIGN,
            target_element="y",
            rationale="Allow multiple open facilities",
            suggested_modification="Reassign y to integer with bounds [0.0, 5.0]",
            severity="major",
        ),
        # 3. SPLIT: Split compound assumption into 2 granular assumptions
        DebriefingCritique(
            perspective=PerspectiveType.THEORY_DRIVEN,
            action=DebriefingAction.SPLIT,
            target_element="Zero defect rate and 100% equipment availability",
            rationale="Over-idealized compound assumption",
            suggested_modification="1. Defect rate bounded by epsilon <= 0.01; 2. Equipment availability stochastic rate >= 0.95",
            severity="critical",
        ),
        # 4. MERGE: Merge market price assumption with linear cost
        DebriefingCritique(
            perspective=PerspectiveType.DATA_DRIVEN,
            action=DebriefingAction.MERGE,
            target_element="Market short-term prices are constant, Linear cost structure without economies of scale",
            rationale="Co-linear economic assumptions",
            suggested_modification="Macroeconomic steady-state with constant short-term prices and locally linear costs",
            severity="minor",
        ),
        # 5. MODIFY: Modify unlimited demand assumption
        DebriefingCritique(
            perspective=PerspectiveType.THEORY_DRIVEN,
            action=DebriefingAction.MODIFY,
            target_element="Demand is unlimited across the entire time horizon",
            rationale="Unbounded assumption",
            suggested_modification="Demand is bounded by regional capacity Q_max = 5000",
            severity="critical",
        ),
        # 6. KEEP: Keep capacity constraint
        DebriefingCritique(
            perspective=PerspectiveType.APPLIED,
            action=DebriefingAction.KEEP,
            target_element="capacity_constraint",
            rationale="Sound and linear",
            severity="minor",
        ),
    ]

    report = DebriefingReport(
        memo=memo,
        critiques=critiques,
        consensus_modifications=["Refine variable naming and bound capacity"],
        defensibility_notes=["[Defense against Theory Peer]: Bounded formulation in Section 3"],
    )

    refined_plan = coordinator.apply_refinement(sample_plan_dict, report)

    # 1. RENAME verification: x1 renamed to x_prod
    assert "x_prod" in refined_plan["variables"]
    assert "x1" not in refined_plan["variables"]
    assert refined_plan["variables"]["x_prod"]["name"] == "x_prod"

    # Cascading update to constraints and objective expression
    capacity_expr = refined_plan["constraints"][0]["expression"]
    assert "x_prod" in capacity_expr
    assert "x1" not in capacity_expr

    obj_expr = refined_plan["objective"]["expression"]
    assert "x_prod" in obj_expr
    assert "x1" not in obj_expr

    # 2. REASSIGN verification: y reassigned to integer with domain [0.0, 5.0]
    assert refined_plan["variables"]["y"]["type"] == "integer"
    assert refined_plan["variables"]["y"]["domain"] == (0.0, 5.0)

    # 3. SPLIT verification: compound assumption split into 2 sub-assumptions
    assumptions_text = " ".join(str(a) for a in refined_plan["assumptions"])
    assert "Zero defect rate and 100% equipment availability" not in assumptions_text
    assert "Defect rate bounded by epsilon <= 0.01" in assumptions_text
    assert "Equipment availability stochastic rate >= 0.95" in assumptions_text

    # 4. MERGE verification: merged assumption added
    assert "Macroeconomic steady-state" in assumptions_text

    # 5. MODIFY verification: modified assumption replaced
    assert "Demand is bounded by regional capacity Q_max = 5000" in assumptions_text

    # 6. KEEP verification: verified_elements records capacity_constraint
    assert "capacity_constraint" in refined_plan["verified_elements"]

    # 7. Metadata and defense notes injection
    assert refined_plan["peer_debriefing_metadata"]["status"] == "refined"
    assert len(refined_plan["defensibility_notes"]) >= 1
    assert len(refined_plan["consensus_modifications"]) >= 1


# -----------------------------------------------------------------------------
# 5. Defensibility Notes Generation & Robustness Tests
# -----------------------------------------------------------------------------

def test_defensibility_notes_content_quality(sample_plan_dict):
    """Verify Defensibility Notes anticipate peer/reviewer doubts and cite defensive strategies."""
    coordinator = PeerDebrieferCoordinator(mock_mode=True)

    memo = ReflectionMemo(
        stage_name="modeling",
        self_explanation="Selected LP",
        uncertain_assumptions=["Uncertainty in supply"],
        discarded_alternatives=["Discarded heuristic genetic algorithm"],
    )

    critiques = [
        DebriefingCritique(
            perspective=PerspectiveType.THEORY_DRIVEN,
            action=DebriefingAction.MODIFY,
            target_element="supply_limit",
            rationale="Lack of dual convergence proof",
            severity="critical",
        ),
        DebriefingCritique(
            perspective=PerspectiveType.DATA_DRIVEN,
            action=DebriefingAction.REASSIGN,
            target_element="unit_cost",
            rationale="Point estimate ignores volatility",
            severity="major",
        ),
        DebriefingCritique(
            perspective=PerspectiveType.APPLIED,
            action=DebriefingAction.SPLIT,
            target_element="solve_time",
            rationale="NP-hard combinatorial scale",
            severity="critical",
        ),
    ]

    notes = coordinator._generate_defensibility_notes(critiques, memo, sample_plan_dict)

    # Check that each perspective is addressed
    assert any("[Defense against Theory Peer on 'supply_limit']" in n for n in notes)
    assert any("[Defense against Data Peer on 'unit_cost']" in n for n in notes)
    assert any("[Defense against Applied Peer on 'solve_time']" in n for n in notes)
    # Check that discarded architecture defense is included
    assert any("[Defense on Architectural Selection]" in n for n in notes)
    assert any("Discarded heuristic genetic algorithm" in n for n in notes)


def test_coordinator_handles_minimal_empty_plan():
    """Verify coordinator handles empty or minimal plan dictionaries without crashing."""
    coordinator = PeerDebrieferCoordinator(mock_mode=True)
    empty_plan = {}

    memo = coordinator._generate_memo(empty_plan)
    # Since _generate_memo is async, run in asyncio
    import asyncio
    memo_result = asyncio.run(memo)
    assert memo_result.stage_name

    report = asyncio.run(coordinator.debrief(empty_plan))
    assert report.memo is not None
    assert len(report.critiques) >= 1

    refined = coordinator.apply_refinement(empty_plan, report)
    assert refined["peer_debriefing_metadata"]["status"] == "refined"


@pytest.mark.asyncio
async def test_llm_gateway_fallback_on_exception(sample_plan_dict):
    """Verify coordinator falls back to heuristic critique when LLM gateway fails."""
    mock_gateway = AsyncMock()
    mock_gateway.acall.side_effect = RuntimeError("Network timeout or provider failure")

    coordinator = PeerDebrieferCoordinator(gateway=mock_gateway, mock_mode=False)
    report = await coordinator.debrief(sample_plan_dict)

    # Fallback to heuristic should still produce valid report
    assert report.memo is not None
    assert len(report.critiques) >= 3
    assert len(report.consensus_modifications) >= 1
    assert len(report.defensibility_notes) >= 1


def test_cross_perspective_consensus_modifications():
    """Verify cross-perspective critique on identical target element triggers high-priority consensus."""
    coordinator = PeerDebrieferCoordinator(mock_mode=True)
    shared_target = "unbounded_production_rate"

    critiques = [
        DebriefingCritique(
            perspective=PerspectiveType.THEORY_DRIVEN,
            action=DebriefingAction.SPLIT,
            target_element=shared_target,
            rationale="Violates dual compactness.",
            severity="critical",
        ),
        DebriefingCritique(
            perspective=PerspectiveType.DATA_DRIVEN,
            action=DebriefingAction.MODIFY,
            target_element=shared_target,
            rationale="Empirical data demonstrates finite capacity envelope.",
            severity="major",
        ),
        DebriefingCritique(
            perspective=PerspectiveType.APPLIED,
            action=DebriefingAction.REASSIGN,
            target_element="solver_thread_count",
            rationale="Single threaded run is slow",
            severity="minor",
        ),
    ]

    consensus = coordinator._synthesize_consensus(critiques, {})
    assert any("【跨视角共识】" in c and shared_target in c for c in consensus)
    assert any("theory_driven & data_driven" in c for c in consensus)


def test_serialization_roundtrip_helpers():
    """Verify from_dict and from_json constructors for ReflectionMemo and DebriefingReport."""
    memo = ReflectionMemo(
        stage_name="testing_stage",
        self_explanation="Self explanation for serialization",
        uncertain_assumptions=["Uncertain A", "Uncertain B"],
        discarded_alternatives=["Alternative X"],
    )

    # ReflectionMemo from_dict & from_json
    memo_dict = memo.to_dict()
    memo_from_d = ReflectionMemo.from_dict(memo_dict)
    assert memo_from_d.stage_name == memo.stage_name

    memo_json = memo.to_json()
    memo_from_j = ReflectionMemo.from_json(memo_json)
    assert memo_from_j.self_explanation == memo.self_explanation

    # DebriefingReport from_dict & from_json
    report = DebriefingReport(
        memo=memo,
        critiques=[
            DebriefingCritique(
                perspective=PerspectiveType.THEORY_DRIVEN,
                action=DebriefingAction.KEEP,
                target_element="conservation_law",
                rationale="Sound law",
                severity="minor",
            )
        ],
        consensus_modifications=["Consensus 1"],
        defensibility_notes=["Defense 1"],
    )

    rep_dict = report.to_dict()
    rep_from_d = DebriefingReport.from_dict(rep_dict)
    assert len(rep_from_d.critiques) == 1
    assert rep_from_d.critiques[0].action == DebriefingAction.KEEP

    rep_json = report.to_json()
    rep_from_j = DebriefingReport.from_json(rep_json)
    assert rep_from_j.consensus_modifications == ["Consensus 1"]
    assert rep_from_j.defensibility_notes == ["Defense 1"]


def test_reassign_binary_and_parameter_bounds():
    """Verify reassign action modifies variable type to binary/continuous and updates parameter specs."""
    coordinator = PeerDebrieferCoordinator(mock_mode=True)
    plan = {
        "variables": {
            "is_active": {
                "name": "is_active",
                "type": "continuous",
                "domain": [0.0, 1.0],
            }
        },
        "parameters": {
            "alpha": {
                "name": "alpha",
                "values": 0.5,
            }
        },
        "assumptions": ["Constant demand parameter alpha"],
    }

    critiques = [
        DebriefingCritique(
            perspective=PerspectiveType.APPLIED,
            action=DebriefingAction.REASSIGN,
            target_element="is_active",
            rationale="Indicator must be strictly binary",
            suggested_modification="Reassign is_active to binary",
            severity="critical",
        ),
        DebriefingCritique(
            perspective=PerspectiveType.DATA_DRIVEN,
            action=DebriefingAction.REASSIGN,
            target_element="alpha",
            rationale="Alpha has variance",
            suggested_modification="Range [0.45, 0.55]",
            severity="minor",
        ),
    ]

    report = DebriefingReport(
        memo=ReflectionMemo(stage_name="init", self_explanation="expl"),
        critiques=critiques,
    )

    refined = coordinator.apply_refinement(plan, report)
    assert refined["variables"]["is_active"]["type"] == "binary"
    assert "reassigned_specification" in refined["parameters"]["alpha"]
    assert refined["parameters"]["alpha"]["reassigned_specification"] == "Range [0.45, 0.55]"

