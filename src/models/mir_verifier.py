"""
Mathematical IR Verifier (MIRVerifier)
======================================

Formal verification engine for Mathematical Intermediate Representations (MIR).
Performs seven-dimensional formal auditing prior to dispatching to concrete solvers:
1. Structural and metadata integrity
2. Domain and commonsense variable bounds
3. Sets and dimension consistency
4. SymPy symbol consistency and algebraic syntax validation
5. Pint dimensional / unit consistency analysis
6. Linearity and problem classification
7. Symbolic summary generation
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set, Tuple, Union
from pydantic import BaseModel, Field

import sympy
from sympy.parsing.sympy_parser import (
    parse_expr,
    standard_transformations,
    implicit_multiplication_application,
    convert_xor,
)

from src.models.mathematical_ir import MathematicalIR, VariableDef, ParameterDef, ConstraintDef

# Optional Pint integration with graceful fallback
try:
    import pint
    _PINT_AVAILABLE = True
except ImportError:
    pint = None
    _PINT_AVAILABLE = False


def _init_unit_registry():
    """Initialize Pint UnitRegistry with domain-specific units (currencies, discrete counts)."""
    if not _PINT_AVAILABLE:
        return None
    ureg = pint.UnitRegistry()
    custom_definitions = [
        "currency = [currency]",
        "USD = [currency] = dollar = dollars",
        "CNY = [currency] = yuan = RMB",
        "EUR = [currency] = euro = euros",
        "count = [] = item = items = unit = units = person = people = vehicle = vehicles = bike = bikes = trip = trips",
        "pct = 0.01 * count = percent",
    ]
    for d in custom_definitions:
        try:
            ureg.define(d)
        except Exception:
            pass
    return ureg


# Standard mathematical built-in functions, constants and keywords
MATH_BUILTINS: Set[str] = {
    "sum", "Sum", "prod", "Prod", "exp", "log", "ln", "sin", "cos", "tan",
    "sqrt", "abs", "max", "min", "pi", "e", "inf", "in", "for", "sum_"
}


class VerificationResult(BaseModel):
    """
    Structured outcome of the MIR verification pipeline.
    """
    is_valid: bool = Field(description="True if zero blocking errors were found")
    errors: List[str] = Field(
        default_factory=list,
        description="Blocking errors violating formal mathematical soundness"
    )
    warnings: List[str] = Field(
        default_factory=list,
        description="Advisory diagnostics, heuristics, and potential modeling traps"
    )
    symbolic_summary: Dict[str, Any] = Field(
        default_factory=dict,
        description="Synthesized mathematical metadata (symbols, dimensionality, linearity)"
    )

    def __bool__(self) -> bool:
        return self.is_valid


class MIRVerifier:
    """
    Formal mathematical verifier for MathematicalIR models.
    """

    def __init__(self, check_units: bool = True, strict_commonsense: bool = False):
        self.check_units = check_units
        self.strict_commonsense = strict_commonsense
        self._ureg = _init_unit_registry() if _PINT_AVAILABLE and check_units else None
        self._transformations = standard_transformations + (
            implicit_multiplication_application,
            convert_xor,
        )

    def verify(self, mir: MathematicalIR) -> VerificationResult:
        """
        Execute full formal verification suite on a MathematicalIR instance.

        Args:
            mir: MathematicalIR instance to audit

        Returns:
            VerificationResult with is_valid, errors, warnings, and symbolic_summary
        """
        errors: List[str] = []
        warnings: List[str] = []
        summary: Dict[str, Any] = {}

        # 1. Problem metadata and structural validation
        self._verify_metadata(mir, errors, warnings)

        # 2. Variable domains and commonsense bounds
        self._verify_domains_and_bounds(mir, errors, warnings)

        # 3. Sets and parameter dimensions consistency
        self._verify_sets_and_dimensions(mir, errors, warnings)

        # 4. SymPy symbol consistency and syntax validation
        self._verify_symbols_and_syntax(mir, errors, warnings, summary)

        # 5. Pint dimensional consistency
        if self.check_units and self._ureg is not None:
            self._verify_units_and_dimensions(mir, errors, warnings)
        elif self.check_units and not _PINT_AVAILABLE:
            warnings.append("Pint library is not installed; full physical unit consistency check skipped.")

        # 6. Finalize symbolic summary
        self._finalize_summary(mir, summary, errors)

        is_valid = len(errors) == 0
        return VerificationResult(
            is_valid=is_valid,
            errors=errors,
            warnings=warnings,
            symbolic_summary=summary,
        )

    # -------------------------------------------------------------------------
    # Internal Verification Steps
    # -------------------------------------------------------------------------

    def _verify_metadata(self, mir: MathematicalIR, errors: List[str], warnings: List[str]) -> None:
        if not mir.problem_id or not mir.problem_id.strip():
            errors.append("Problem ID cannot be empty.")

        if not mir.variables:
            errors.append("Model must define at least one decision variable.")

        if mir.objective.sense not in ("minimize", "maximize"):
            errors.append(f"Invalid objective sense '{mir.objective.sense}'. Must be 'minimize' or 'maximize'.")

        if not mir.objective.target or not mir.objective.target.strip():
            errors.append("Objective target name cannot be empty.")

        if not mir.objective.expression or not mir.objective.expression.strip():
            errors.append("Objective expression cannot be empty.")

    def _verify_domains_and_bounds(self, mir: MathematicalIR, errors: List[str], warnings: List[str]) -> None:
        """Verify variable upper/lower bounds and domain commonsense."""
        for name, var in mir.variables.items():
            lb, ub = var.domain

            # Lower bound > upper bound
            if lb is not None and ub is not None:
                if lb > ub:
                    errors.append(
                        f"Variable '{name}' domain conflict: lower bound ({lb}) > upper bound ({ub})."
                    )
                elif lb == ub:
                    warnings.append(
                        f"Variable '{name}' domain is fixed to a single point ({lb})."
                    )

            # Binary domain check
            if var.type == "binary":
                if lb is not None and (lb < 0 or lb > 1):
                    errors.append(
                        f"Binary variable '{name}' has invalid lower bound ({lb}); must be within [0, 1]."
                    )
                if ub is not None and (ub < 0 or ub > 1):
                    errors.append(
                        f"Binary variable '{name}' has invalid upper bound ({ub}); must be within [0, 1]."
                    )

            # Integer domain fractional check
            if var.type == "integer":
                if lb is not None and not lb.is_integer():
                    warnings.append(f"Integer variable '{name}' has fractional lower bound ({lb}).")
                if ub is not None and not ub.is_integer():
                    warnings.append(f"Integer variable '{name}' has fractional upper bound ({ub}).")

            # Non-negativity commonsense check
            non_negative_keywords = ("flow", "count", "stock", "demand", "supply", "capacity", "distance", "mass", "quantity")
            if any(kw in name.lower() or kw in var.description.lower() for kw in non_negative_keywords):
                if lb is not None and lb < 0:
                    msg = f"Variable '{name}' appears to denote a non-negative quantity but has negative lower bound ({lb})."
                    if self.strict_commonsense:
                        errors.append(msg)
                    else:
                        warnings.append(msg)

    def _verify_sets_and_dimensions(self, mir: MathematicalIR, errors: List[str], warnings: List[str]) -> None:
        """Verify sets declaration and references across variables and parameters."""
        for set_name, items in mir.sets.items():
            if not items:
                warnings.append(f"Declared set '{set_name}' is empty.")
            elif len(items) != len(set(items)):
                warnings.append(f"Declared set '{set_name}' contains duplicate elements.")

        # Check variable dimensions
        for var_name, var in mir.variables.items():
            for d in var.dim:
                if d not in mir.sets:
                    errors.append(
                        f"Variable '{var_name}' references undeclared set '{d}' in dimensions {var.dim}."
                    )

        # Check parameter dimensions and value shape
        for param_name, param in mir.parameters.items():
            for d in param.dim:
                if d not in mir.sets:
                    errors.append(
                        f"Parameter '{param_name}' references undeclared set '{d}' in dimensions {param.dim}."
                    )

            # Check 1D parameter array length match
            if param.values is not None and isinstance(param.values, (list, tuple)) and len(param.dim) == 1:
                target_set = mir.sets.get(param.dim[0])
                if target_set and len(param.values) != len(target_set):
                    errors.append(
                        f"Parameter '{param_name}' values length ({len(param.values)}) does not match "
                        f"set '{param.dim[0]}' size ({len(target_set)})."
                    )

    def _verify_symbols_and_syntax(
        self,
        mir: MathematicalIR,
        errors: List[str],
        warnings: List[str],
        summary: Dict[str, Any]
    ) -> None:
        """Audit algebraic syntax and symbol consistency using SymPy."""
        declared_variables: Set[str] = set(mir.variables.keys())
        declared_parameters: Set[str] = set(mir.parameters.keys())
        declared_sets: Set[str] = set(mir.sets.keys())

        # Track free symbols across problem
        summary["objective_symbols"] = []
        summary["constraint_symbols"] = {}

        # 4.1 Audit Objective Expression
        obj_expr_str = mir.objective.expression
        obj_bound_indices, obj_sets_in_sum = self._extract_summation_bindings(obj_expr_str)

        # Check sets in objective summation
        for s_name in obj_sets_in_sum:
            if s_name not in declared_sets:
                errors.append(
                    f"Objective expression references undeclared set '{s_name}' in summation."
                )

        # Syntax check for objective
        syntax_ok, syntax_msg = self._check_expression_syntax(obj_expr_str)
        if not syntax_ok:
            errors.append(f"Objective expression syntax error: {syntax_msg}")

        # Symbol consistency check for objective
        obj_tokens = self._extract_identifier_tokens(obj_expr_str)
        allowed_in_obj = declared_variables | declared_parameters | declared_sets | obj_bound_indices | MATH_BUILTINS
        obj_symbols_used = []
        for token in obj_tokens:
            if token not in allowed_in_obj:
                errors.append(f"Objective expression references undeclared symbol '{token}'.")
            elif token in declared_variables or token in declared_parameters:
                obj_symbols_used.append(token)
        summary["objective_symbols"] = sorted(set(obj_symbols_used))

        # 4.2 Audit Constraint Expressions
        for c in mir.constraints:
            c_bound_indices: Set[str] = set()

            # Process foreach clauses
            for item in c.foreach:
                item = item.strip()
                if " in " in item:
                    idx_str, s_name = item.split(" in ", 1)
                    s_name = s_name.strip()
                    if s_name not in declared_sets:
                        errors.append(
                            f"Constraint '{c.name}' foreach references undeclared set '{s_name}'."
                        )
                    for idx in idx_str.split(","):
                        if idx.strip():
                            c_bound_indices.add(idx.strip())
                elif item in declared_sets:
                    # Generic loop index names associated with declared sets
                    # Infer index letters or accept standard indices (i, j, k, t, etc.)
                    # Also collect any single letters indexing dimensions matching this set
                    c_bound_indices.update(self._infer_indices_for_set(mir, item, c.expression))
                else:
                    # Item could be a bare loop index or an undeclared set
                    if item.isidentifier() and len(item) <= 2:
                        c_bound_indices.add(item)
                    else:
                        errors.append(
                            f"Constraint '{c.name}' foreach references undeclared set '{item}'."
                        )

            # Process summation clauses inside constraint
            sum_indices, sum_sets = self._extract_summation_bindings(c.expression)
            for s_name in sum_sets:
                if s_name not in declared_sets:
                    errors.append(
                        f"Constraint '{c.name}' summation references undeclared set '{s_name}'."
                    )
            c_bound_indices.update(sum_indices)

            # Check bracket balance and mathematical syntax
            c_syntax_ok, c_syntax_msg = self._check_expression_syntax(c.expression)
            if not c_syntax_ok:
                errors.append(f"Constraint '{c.name}' mathematical syntax error: {c_syntax_msg}")

            # Check sense operator consistency if explicit in expression
            self._check_relational_sense_match(c, warnings)

            # Check symbol declarations in constraint
            c_tokens = self._extract_identifier_tokens(c.expression)
            allowed_in_c = declared_variables | declared_parameters | declared_sets | c_bound_indices | MATH_BUILTINS
            c_symbols_used = []
            for token in c_tokens:
                if token not in allowed_in_c:
                    errors.append(f"Constraint '{c.name}' references undeclared symbol '{token}'.")
                elif token in declared_variables or token in declared_parameters:
                    c_symbols_used.append(token)

            summary["constraint_symbols"][c.name] = sorted(set(c_symbols_used))

    def _infer_indices_for_set(self, mir: MathematicalIR, set_name: str, expression: str) -> Set[str]:
        """Infer loop indices bound to a set in a constraint without explicit 'i in Set' declaration."""
        inferred = {"i", "j", "k", "t", "m", "n", set_name.lower()[:3]}
        # Look for variables or parameters indexed in this expression
        # e.g. flow[i, j] where flow dim is [origins, destinations]
        subscript_matches = re.findall(r'([a-zA-Z_]\w*)\s*\[([^\]]+)\]', expression)
        for base_name, idx_group in subscript_matches:
            dim_list = None
            if base_name in mir.variables:
                dim_list = mir.variables[base_name].dim
            elif base_name in mir.parameters:
                dim_list = mir.parameters[base_name].dim

            if dim_list and set_name in dim_list:
                indices = [idx.strip() for idx in idx_group.split(",") if idx.strip()]
                for d, idx in zip(dim_list, indices):
                    if d == set_name:
                        inferred.add(idx)
        return inferred

    def _extract_summation_bindings(self, expr_str: str) -> Tuple[Set[str], Set[str]]:
        """Extract loop index variables and referenced sets from sum_{...} clauses."""
        bound_indices: Set[str] = set()
        referenced_sets: Set[str] = set()

        matches = re.findall(r'(?:\\sum|sum)_\{([^}]+)\}', expr_str)
        for clause in matches:
            parts = [p.strip() for p in clause.split(",") if p.strip()]
            for p in parts:
                if " in " in p:
                    idx_part, set_part = p.split(" in ", 1)
                    referenced_sets.add(set_part.strip())
                    for idx in idx_part.split():
                        bound_indices.add(idx.strip())
                elif r"\in" in p:
                    idx_part, set_part = p.split(r"\in", 1)
                    referenced_sets.add(set_part.strip())
                    for idx in idx_part.split():
                        bound_indices.add(idx.strip())
                elif ".." in p:
                    # Range iteration: i in 1..n
                    sub = re.match(r'([a-zA-Z_]\w*)\s*(?:in|=)\s*', p)
                    if sub:
                        bound_indices.add(sub.group(1))

        return bound_indices, referenced_sets

    def _extract_identifier_tokens(self, expr_str: str) -> Set[str]:
        """Extract all identifier tokens from an algebraic formula."""
        # Find all word tokens
        tokens = set(re.findall(r'\b[a-zA-Z_]\w*\b', expr_str))
        return tokens

    def _check_expression_syntax(self, expr_str: str) -> Tuple[bool, str]:
        """Audit bracket balance and parse mathematical expression through SymPy."""
        # 1. Bracket balance
        stack = []
        pairs = {')': '(', ']': '[', '}': '{'}
        for idx, ch in enumerate(expr_str):
            if ch in '([{':
                stack.append((ch, idx))
            elif ch in ')]}':
                if not stack or stack[-1][0] != pairs[ch]:
                    return False, f"Unbalanced or mismatched bracket '{ch}' at index {idx}"
                stack.pop()
        if stack:
            return False, f"Unclosed bracket '{stack[-1][0]}' at index {stack[-1][1]}"

        # 2. Prepare for SymPy parsing:
        # Strip sum_{...} decorators
        cleaned = re.sub(r'(?:\\sum|sum)_\{[^}]+\}', '', expr_str)
        # Convert subscripts var[i, j] to var_i_j
        cleaned = re.sub(
            r'\[([^\]]+)\]',
            lambda m: '_' + re.sub(r'[\s,]+', '_', m.group(1).strip()),
            cleaned
        )

        try:
            parse_expr(cleaned, transformations=self._transformations)
            return True, "Valid"
        except Exception as ex:
            return False, str(ex)

    def _check_relational_sense_match(self, c: ConstraintDef, warnings: List[str]) -> None:
        """Check whether explicit relational operators in the constraint string match .sense."""
        if "<=" in c.expression and c.sense != "<=":
            warnings.append(
                f"Constraint '{c.name}' has '<=' in expression but declared sense is '{c.sense}'."
            )
        elif ">=" in c.expression and c.sense != ">=":
            warnings.append(
                f"Constraint '{c.name}' has '>=' in expression but declared sense is '{c.sense}'."
            )
        elif "==" in c.expression and c.sense != "==":
            warnings.append(
                f"Constraint '{c.name}' has '==' in expression but declared sense is '{c.sense}'."
            )

    # -------------------------------------------------------------------------
    # Pint Unit & Dimensionality Consistency
    # -------------------------------------------------------------------------

    def _clean_expr_for_units(self, expr: str) -> str:
        """Simplify summations and index brackets so Pint can evaluate composite units."""
        # 1. Replace sum_{...} (inner) with (inner)
        s = re.sub(r'(?:\\sum|sum)_\{[^}]+\}\s*\((.*?)\)', r'(\1)', expr)
        # 2. Replace sum_{...} inner with inner
        s = re.sub(r'(?:\\sum|sum)_\{[^}]+\}\s*([a-zA-Z_]\w*(?:\[[^\]]+\])?)', r'\1', s)
        # 3. Replace indexed variables var[...] with var
        s = re.sub(r'([a-zA-Z_]\w*)\s*\[[^\]]+\]', r'\1', s)
        return s

    def _build_unit_env(self, mir: MathematicalIR) -> Tuple[Dict[str, Any], Set[str]]:
        """Construct evaluation context mapping symbols to Pint quantities."""
        ureg = self._ureg
        env: Dict[str, Any] = {}
        symbols_with_declared_units: Set[str] = set()

        for name, var in mir.variables.items():
            if var.unit:
                try:
                    env[name] = 1.0 * ureg(var.unit)
                    symbols_with_declared_units.add(name)
                except Exception:
                    env[name] = 1.0 * ureg.dimensionless
            else:
                env[name] = 1.0 * ureg.dimensionless

        for name, param in mir.parameters.items():
            if param.unit:
                try:
                    env[name] = 1.0 * ureg(param.unit)
                    symbols_with_declared_units.add(name)
                except Exception:
                    env[name] = 1.0 * ureg.dimensionless
            else:
                env[name] = 1.0 * ureg.dimensionless

        return env, symbols_with_declared_units

    def _verify_units_and_dimensions(
        self,
        mir: MathematicalIR,
        errors: List[str],
        warnings: List[str]
    ) -> None:
        """Audit dimensional compatibility of constraints and objective using Pint."""
        ureg = self._ureg
        env, unit_symbols = self._build_unit_env(mir)

        # 5.1 Objective Unit Verification
        if mir.objective.unit:
            try:
                target_unit_q = 1.0 * ureg(mir.objective.unit)
                target_dim = target_unit_q.dimensionality
            except Exception as ex:
                warnings.append(f"Unable to parse objective unit '{mir.objective.unit}' in Pint: {ex}")
                target_dim = None

            cleaned_obj = self._clean_expr_for_units(mir.objective.expression)
            try:
                obj_q = eval(cleaned_obj, {"__builtins__": None}, env)
                if hasattr(obj_q, "dimensionality") and target_dim is not None:
                    # Check if objective expression contains unit-carrying entities
                    obj_tokens = set(re.findall(r'\b[a-zA-Z_]\w*\b', cleaned_obj))
                    if obj_tokens.intersection(unit_symbols):
                        if obj_q.dimensionality != target_dim:
                            errors.append(
                                f"Objective unit mismatch: expression evaluates to dimensionality "
                                f"{obj_q.dimensionality} ({obj_q.units}), but declared objective "
                                f"unit '{mir.objective.unit}' has dimensionality {target_dim}."
                            )
            except Exception as ex:
                if "DimensionalityError" in type(ex).__name__:
                    errors.append(f"Objective expression has additive dimensional conflict: {ex}")

        # 5.2 Constraint Units Verification
        for c in mir.constraints:
            cleaned_c = self._clean_expr_for_units(c.expression)
            op_match = re.search(r'(<=|>=|==)', cleaned_c)

            if op_match:
                lhs_str = cleaned_c[:op_match.start()].strip()
                rhs_str = cleaned_c[op_match.end():].strip()
            else:
                lhs_str = cleaned_c.strip()
                rhs_str = None

            lhs_q = None
            rhs_q = None
            lhs_has_unit = False
            rhs_has_unit = False

            # Evaluate LHS
            try:
                lhs_tokens = set(re.findall(r'\b[a-zA-Z_]\w*\b', lhs_str))
                lhs_has_unit = bool(lhs_tokens.intersection(unit_symbols))
                lhs_q = eval(lhs_str, {"__builtins__": None}, env)
            except Exception as ex:
                if "DimensionalityError" in type(ex).__name__:
                    errors.append(f"Constraint '{c.name}' has additive dimensional mismatch on LHS: {ex}")

            # Evaluate RHS
            if rhs_str:
                try:
                    rhs_tokens = set(re.findall(r'\b[a-zA-Z_]\w*\b', rhs_str))
                    rhs_has_unit = bool(rhs_tokens.intersection(unit_symbols))
                    rhs_q = eval(rhs_str, {"__builtins__": None}, env)
                except Exception as ex:
                    if "DimensionalityError" in type(ex).__name__:
                        errors.append(f"Constraint '{c.name}' has additive dimensional mismatch on RHS: {ex}")

            # Dimensional comparison between LHS and RHS
            if (
                lhs_q is not None
                and rhs_q is not None
                and hasattr(lhs_q, "dimensionality")
                and hasattr(rhs_q, "dimensionality")
                and lhs_has_unit
                and rhs_has_unit
            ):
                if lhs_q.dimensionality != rhs_q.dimensionality:
                    errors.append(
                        f"Constraint '{c.name}' dimensional mismatch: LHS has dimensionality "
                        f"{lhs_q.dimensionality} ({lhs_q.units}) but RHS has dimensionality "
                        f"{rhs_q.dimensionality} ({rhs_q.units})."
                    )

    # -------------------------------------------------------------------------
    # Symbolic Summary & Linearity Analysis
    # -------------------------------------------------------------------------

    def _finalize_summary(
        self,
        mir: MathematicalIR,
        summary: Dict[str, Any],
        errors: List[str]
    ) -> None:
        """Synthesize metrics, problem taxonomy, and linearity diagnostics."""
        summary["problem_id"] = mir.problem_id
        summary["problem_type"] = mir.problem_type
        summary["num_variables"] = len(mir.variables)
        summary["num_parameters"] = len(mir.parameters)
        summary["num_constraints"] = len(mir.constraints)
        summary["num_sets"] = len(mir.sets)
        summary["declared_sets"] = list(mir.sets.keys())

        # Breakdown by variable type
        type_counts = {"continuous": 0, "integer": 0, "binary": 0}
        for var in mir.variables.values():
            type_counts[var.type] = type_counts.get(var.type, 0) + 1
        summary["variables_by_type"] = type_counts

        has_discrete = type_counts["integer"] > 0 or type_counts["binary"] > 0
        summary["has_discrete_variables"] = has_discrete

        # Linearity assessment
        is_linear = self._assess_problem_linearity(mir)
        summary["is_linear"] = is_linear

        # Suggested problem classification
        if is_linear:
            classification = "MILP" if has_discrete else "LP"
        else:
            classification = "MINLP" if has_discrete else "NLP"
        summary["problem_classification"] = classification

    def _assess_problem_linearity(self, mir: MathematicalIR) -> bool:
        """Test whether objective and constraints are linear in decision variables."""
        var_symbols = {sympy.Symbol(name): name for name in mir.variables.keys()}
        if not var_symbols:
            return True

        # Check objective linearity
        obj_clean = self._clean_expr_for_units(mir.objective.expression)
        if not self._is_linear_expression(obj_clean, var_symbols):
            return False

        # Check constraints linearity
        for c in mir.constraints:
            c_clean = self._clean_expr_for_units(c.expression)
            for op in ("<=", ">=", "=="):
                if op in c_clean:
                    parts = c_clean.split(op)
                    c_clean = f"({parts[0]}) - ({parts[1]})"
                    break
            if not self._is_linear_expression(c_clean, var_symbols):
                return False

        return True

    def _is_linear_expression(self, expr_str: str, var_symbols: Dict[sympy.Symbol, str]) -> bool:
        """Determine if expression's second derivatives w.r.t decision variables are all 0."""
        # Replace non-linear function names or parse directly
        try:
            s_clean = re.sub(r'\[([^\]]+)\]', '', expr_str)
            parsed = parse_expr(s_clean, transformations=self._transformations)

            symbols_present = [s for s in var_symbols.keys() if s in parsed.free_symbols]
            for i, v1 in enumerate(symbols_present):
                # Check second derivative
                if sympy.diff(parsed, v1, 2) != 0:
                    return False
                # Check cross derivative
                for v2 in symbols_present[i:]:
                    if sympy.diff(parsed, v1, v2) != 0:
                        return False
            return True
        except Exception:
            # If complex or unparseable, conservatively inspect quadratic terms
            if "**" in expr_str or "^" in expr_str:
                return False
            return True
