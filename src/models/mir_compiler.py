"""
Mathematical IR Compiler (MIRCompiler)
=====================================

Compiles strongly-typed Mathematical Intermediate Representation (MathematicalIR)
into standalone, executable Python optimization scripts with built-in independent
solution verification.

Supported backends:
- "pulp": Linear Programming (LP) and Mixed-Integer Linear Programming (MILP)
- "scipy": Nonlinear Programming (NLP) via scipy.optimize.minimize
- "auto": Automatically dispatches to "pulp" or "scipy" based on problem_type
"""

from __future__ import annotations

import itertools
import re
from typing import Any, Dict, List, Optional, Tuple, Union

from src.models.mathematical_ir import (
    MathematicalIR,
    VariableDef,
    ParameterDef,
    ConstraintDef,
    ObjectiveDef,
)


def _clean_identifier(name: str) -> str:
    """Sanitize arbitrary string into a valid Python identifier or tag."""
    cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", name.strip())
    if cleaned and cleaned[0].isdigit():
        cleaned = f"_{cleaned}"
    return cleaned or "item"


def _format_parameter(name: str, param: ParameterDef, sets: Dict[str, List[str]]) -> str:
    """
    Format a parameter definition into clean, valid Python assignment code.
    Handles scalars, 1D vectors indexed by a set, 2D matrices, and higher-order tensors.
    """
    dim = param.dim
    vals = param.values

    # Scalar parameter or uninitialized
    if not dim or vals is None:
        if vals is None:
            return f"{name} = 0.0"
        return f"{name} = {repr(vals)}"

    # 1D vector parameter
    if len(dim) == 1:
        s_name = dim[0]
        s_items = sets.get(s_name, [])
        if isinstance(vals, dict):
            return f"{name} = {repr(vals)}"
        if isinstance(vals, (list, tuple)) and len(vals) == len(s_items) and s_items:
            lines = [f"    {repr(k)}: {repr(v)}," for k, v in zip(s_items, vals)]
            return f"{name} = {{\n" + "\n".join(lines) + "\n}"
        return f"{name} = {repr(vals)}"

    # 2D matrix parameter
    if len(dim) == 2:
        s1_name, s2_name = dim[0], dim[1]
        s1_items = sets.get(s1_name, [])
        s2_items = sets.get(s2_name, [])
        if isinstance(vals, dict):
            return f"{name} = {repr(vals)}"
        if (
            isinstance(vals, (list, tuple))
            and len(vals) == len(s1_items)
            and s1_items
            and s2_items
        ):
            lines = []
            for i, item1 in enumerate(s1_items):
                row = vals[i]
                for j, item2 in enumerate(s2_items):
                    val_ij = row[j] if isinstance(row, (list, tuple)) and j < len(row) else 0.0
                    lines.append(f"    ({repr(item1)}, {repr(item2)}): {repr(val_ij)},")
            return f"{name} = {{\n" + "\n".join(lines) + "\n}"
        return f"{name} = {repr(vals)}"

    # Multi-dimensional (3D+) parameter
    all_sets = [sets.get(d, []) for d in dim]
    if all(len(s) > 0 for s in all_sets) and isinstance(vals, (list, tuple)):
        lines = []
        for combo in itertools.product(*all_sets):
            cur = vals
            for idx, d_name in enumerate(dim):
                elem_idx = sets[d_name].index(combo[idx])
                if isinstance(cur, (list, tuple)) and elem_idx < len(cur):
                    cur = cur[elem_idx]
                else:
                    cur = 0.0
                    break
            lines.append(f"    {repr(combo)}: {repr(cur)},")
        return f"{name} = {{\n" + "\n".join(lines) + "\n}"

    return f"{name} = {repr(vals)}"


def _parse_foreach_item(
    item: str, mir: MathematicalIR, expression: str
) -> Tuple[str, str]:
    """
    Parse a foreach item into (loop_var, set_name).
    Supports explicit syntax 'i in origins' or implicit set name 'origins'.
    """
    item = item.strip()
    if " in " in item:
        var_part, set_part = item.split(" in ", 1)
        return var_part.strip(), set_part.strip()
    if r"\in" in item:
        var_part, set_part = item.split(r"\in", 1)
        return var_part.strip(), set_part.strip()

    set_name = item
    # Look for subscript indexing matching set_name in expression
    subscript_matches = re.findall(r"([a-zA-Z_]\w*)\s*\[([^\]]+)\]", expression)
    for base_name, idx_group in subscript_matches:
        dim = None
        if base_name in mir.parameters:
            dim = mir.parameters[base_name].dim
        elif base_name in mir.variables:
            dim = mir.variables[base_name].dim

        if dim and set_name in dim:
            indices = [idx.strip() for idx in idx_group.split(",") if idx.strip()]
            pos = dim.index(set_name)
            if pos < len(indices):
                return indices[pos], set_name

    # Fallback to standard convention
    cand = set_name.lower()[0]
    if cand.isidentifier() and cand not in ("0", "1", "2"):
        return cand, set_name
    return "i", set_name


def _parse_constraint_sides(expression: str, sense: str) -> Tuple[str, str, str]:
    """
    Split mathematical constraint expression into LHS, RHS, and relational operator.
    """
    expr = expression.strip()
    for op in ("<=", ">=", "==", "="):
        if op in expr:
            parts = expr.split(op, 1)
            rel_op = "==" if op == "=" else op
            return parts[0].strip(), parts[1].strip(), rel_op

    # No relational operator explicitly present in string: rely on .sense
    return expr, "0.0", sense


def _convert_sum_expression(expr: str, sum_func: str = "pulp.lpSum") -> str:
    """
    Transform algebraic summation syntax into Python generators.
    e.g. 'sum_{i in origins, j in destinations} (unit_cost[i,j] * flow[i,j])'
    -> 'pulp.lpSum(unit_cost[i,j] * flow[i,j] for i in origins for j in destinations)'
    """
    pattern = re.compile(r"(?:\\sum|sum)_\{([^}]+)\}")
    pos = 0
    result: List[str] = []

    while pos < len(expr):
        m = pattern.search(expr, pos)
        if not m:
            result.append(expr[pos:])
            break

        result.append(expr[pos:m.start()])
        clause = m.group(1).strip()

        # Parse index iterations
        parts = [p.strip() for p in clause.split(",") if p.strip()]
        for_clauses = []
        for p in parts:
            if " in " in p:
                idx, sname = p.split(" in ", 1)
                for_clauses.append(f"for {idx.strip()} in {sname.strip()}")
            elif r"\in" in p:
                idx, sname = p.split(r"\in", 1)
                for_clauses.append(f"for {idx.strip()} in {sname.strip()}")
            elif ".." in p:
                sub = re.match(r"([a-zA-Z_]\w*)\s*(?:in|=)\s*(\w+)\.\.(\w+)", p)
                if sub:
                    idx, start, end = sub.groups()
                    for_clauses.append(f"for {idx} in range({start}, {end} + 1)")

        generators = " ".join(for_clauses)

        # Scan for the summation body
        end_idx = m.end()
        while end_idx < len(expr) and expr[end_idx].isspace():
            end_idx += 1

        if end_idx < len(expr) and expr[end_idx] == "(":
            # Extract balanced parenthesis body
            depth = 1
            cur = end_idx + 1
            while cur < len(expr) and depth > 0:
                if expr[cur] == "(":
                    depth += 1
                elif expr[cur] == ")":
                    depth -= 1
                cur += 1
            body = expr[end_idx + 1 : cur - 1].strip()
            pos = cur
        else:
            # Extract unparenthesized operand up to top-level operator
            cur = end_idx
            bracket_depth = 0
            while cur < len(expr):
                ch = expr[cur]
                if ch in ("(", "["):
                    bracket_depth += 1
                elif ch in (")", "]"):
                    bracket_depth -= 1
                elif bracket_depth == 0 and ch in "+-<=,":
                    break
                cur += 1
            body = expr[end_idx:cur].strip()
            pos = cur

        body_converted = _convert_sum_expression(body, sum_func)
        result.append(f"{sum_func}({body_converted} {generators})")

    res_str = "".join(result)
    # Convert mathematical power operator ^ to Python **
    res_str = re.sub(r"(?<!\*)\^(?!\*)", "**", res_str)
    return res_str


class MIRCompiler:
    """
    Mathematical IR Compiler.
    Translates MathematicalIR problem definitions into Python optimization scripts
    for PuLP or SciPy backends, including self-contained solution verification.
    """

    def __init__(self, default_backend: str = "auto"):
        self.default_backend = default_backend

    def compile(
        self_or_mir: Union[MIRCompiler, MathematicalIR],
        mir: Optional[Union[MathematicalIR, str]] = None,
        backend: str = "auto",
    ) -> str:
        """
        Compile MathematicalIR into Python executable code.

        Supports both instance call:
            compiler = MIRCompiler()
            code = compiler.compile(mir, backend="auto")
        and classmethod-style call:
            code = MIRCompiler.compile(mir, backend="auto")

        Args:
            self_or_mir: MIRCompiler instance or MathematicalIR model
            mir: MathematicalIR instance (when called on instance) or backend string
            backend: Target backend: "auto", "pulp", or "scipy"

        Returns:
            A string containing the full, executable Python code script.

        Raises:
            ValueError: If an unsupported backend is specified.
        """
        if isinstance(self_or_mir, MathematicalIR):
            mir_obj = self_or_mir
            target_backend = mir if isinstance(mir, str) else backend
            return MIRCompiler().compile(mir_obj, backend=target_backend)

        compiler: MIRCompiler = self_or_mir
        if not isinstance(mir, MathematicalIR):
            raise TypeError(f"Expected MathematicalIR instance for 'mir', got {type(mir)}")

        effective_backend = backend.lower() if backend != "auto" else compiler.default_backend.lower()

        if effective_backend == "auto":
            prob_type = mir.problem_type.lower()
            if "nonlinear" in prob_type or prob_type in ("nlp", "minlp"):
                effective_backend = "scipy"
            elif "linear" in prob_type or prob_type in ("lp", "milp"):
                effective_backend = "pulp"
            else:
                effective_backend = "pulp"

        if effective_backend == "pulp":
            return compiler._compile_pulp(mir)
        elif effective_backend == "scipy":
            return compiler._compile_scipy(mir)
        else:
            raise ValueError(
                f"Unsupported backend '{backend}'. Supported backends: 'pulp', 'scipy', 'auto'."
            )

    # -------------------------------------------------------------------------
    # PuLP Backend Code Generator
    # -------------------------------------------------------------------------

    def _compile_pulp(self, mir: MathematicalIR) -> str:
        """Generate executable PuLP optimization code with independent verification."""
        lines: List[str] = []

        # 1. Header & imports
        lines.append('"""')
        lines.append(f"Auto-generated PuLP Solver Script for MathematicalIR Problem: {mir.problem_id}")
        lines.append(f"Problem Classification: {mir.problem_type}")
        lines.append("Generated by: MathModel-MultiAgentSystem (MIRCompiler)")
        lines.append('"""')
        lines.append("")
        lines.append("import pulp")
        lines.append("import numpy as np")
        lines.append("")

        # 2. Problem initialization
        prob_name = _clean_identifier(mir.problem_id)
        sense_pulp = "pulp.LpMaximize" if mir.objective.sense.lower() == "maximize" else "pulp.LpMinimize"
        lines.append("# ==============================================================================")
        lines.append("# 1. Problem Initialization")
        lines.append("# ==============================================================================")
        lines.append(f'prob = pulp.LpProblem("{prob_name}", {sense_pulp})')
        lines.append("")

        # 3. Sets
        if mir.sets:
            lines.append("# ==============================================================================")
            lines.append("# 2. Discrete Index Sets")
            lines.append("# ==============================================================================")
            for set_name, set_items in mir.sets.items():
                lines.append(f"{set_name} = {repr(list(set_items))}")
            lines.append("")

        # 4. Parameters
        if mir.parameters:
            lines.append("# ==============================================================================")
            lines.append("# 3. Input Parameters & Constants")
            lines.append("# ==============================================================================")
            for param_name, param in mir.parameters.items():
                lines.append(_format_parameter(param_name, param, mir.sets))
            lines.append("")

        # 5. Decision Variables
        lines.append("# ==============================================================================")
        lines.append("# 4. Decision Variables")
        lines.append("# ==============================================================================")
        for var_name, var in mir.variables.items():
            cat_map = {
                "continuous": "pulp.LpContinuous",
                "integer": "pulp.LpInteger",
                "binary": "pulp.LpBinary",
            }
            cat = cat_map.get(var.type.lower(), "pulp.LpContinuous")

            if var.type.lower() == "binary":
                lb_str = "0.0"
                ub_str = "1.0"
            else:
                lb_str = repr(float(var.domain[0])) if var.domain[0] is not None else "None"
                ub_str = repr(float(var.domain[1])) if var.domain[1] is not None else "None"

            if len(var.dim) == 0:
                # Scalar variable
                lines.append(
                    f'{var_name} = pulp.LpVariable("{var_name}", lowBound={lb_str}, upBound={ub_str}, cat={cat})'
                )
            elif len(var.dim) == 1:
                # 1D variable
                lines.append(
                    f'{var_name} = pulp.LpVariable.dicts("{var_name}", {var.dim[0]}, lowBound={lb_str}, upBound={ub_str}, cat={cat})'
                )
            else:
                # Multi-dimensional variable (2D+)
                idx_names = [f"i_{k}" for k in range(len(var.dim))]
                tuple_expr = f"({', '.join(idx_names)})"
                loop_expr = " ".join(f"for {idx_names[k]} in {var.dim[k]}" for k in range(len(var.dim)))
                idx_list_code = f"[{tuple_expr} {loop_expr}]"
                lines.append(f"{var_name}_indices = {idx_list_code}")
                lines.append(
                    f'{var_name} = pulp.LpVariable.dicts("{var_name}", {var_name}_indices, lowBound={lb_str}, upBound={ub_str}, cat={cat})'
                )
        lines.append("")

        # 6. Objective Function
        lines.append("# ==============================================================================")
        lines.append("# 5. Objective Function")
        lines.append("# ==============================================================================")
        obj_expr_pulp = _convert_sum_expression(mir.objective.expression, sum_func="pulp.lpSum")
        clean_target = _clean_identifier(mir.objective.target)
        lines.append(f'prob += ({obj_expr_pulp}), "{clean_target}"')
        lines.append("")

        # 7. Constraints
        if mir.constraints:
            lines.append("# ==============================================================================")
            lines.append("# 6. Mathematical Constraints")
            lines.append("# ==============================================================================")
            for c in mir.constraints:
                lhs, rhs, op = _parse_constraint_sides(c.expression, c.sense)
                lhs_pulp = _convert_sum_expression(lhs, sum_func="pulp.lpSum")
                rhs_pulp = _convert_sum_expression(rhs, sum_func="pulp.lpSum")
                c_name_clean = _clean_identifier(c.name)

                if not c.foreach:
                    # Scalar constraint
                    lines.append(f'prob += ({lhs_pulp} {op} {rhs_pulp}), "{c_name_clean}"')
                else:
                    # Foreach looped constraint
                    bindings = [_parse_foreach_item(item, mir, c.expression) for item in c.foreach]
                    indent = ""
                    for loop_var, set_name in bindings:
                        lines.append(f"{indent}for {loop_var} in {set_name}:")
                        indent += "    "
                    tag_str = "_".join(f"{{{b[0]}}}" for b in bindings)
                    lines.append(
                        f'{indent}prob += ({lhs_pulp} {op} {rhs_pulp}), f"{c_name_clean}_{tag_str}"'
                    )
            lines.append("")

        # 8. Solve execution
        lines.append("# ==============================================================================")
        lines.append("# 7. Solve Problem via Solver")
        lines.append("# ==============================================================================")
        lines.append("solver = pulp.PULP_CBC_CMD(msg=0)")
        lines.append("prob.solve(solver)")
        lines.append("")
        lines.append("solver_status = pulp.LpStatus.get(prob.status, 'Unknown')")
        lines.append(
            "obj_val = float(pulp.value(prob.objective)) if pulp.value(prob.objective) is not None else 0.0"
        )
        lines.append("")

        # 9. Independent Solution Verification
        lines.append("# ==============================================================================")
        lines.append("# 8. Independent Solution Verification (Zero Blind Trust Protocol)")
        lines.append("# ==============================================================================")
        lines.append("solution_vars = {}")
        for var_name, var in mir.variables.items():
            if len(var.dim) == 0:
                lines.append(
                    f"solution_vars['{var_name}'] = float(pulp.value({var_name})) if pulp.value({var_name}) is not None else 0.0"
                )
                lines.append(f"{var_name} = solution_vars['{var_name}']")
            else:
                lines.append(
                    f"solution_vars['{var_name}'] = {{k: (float(pulp.value(v)) if pulp.value(v) is not None else 0.0) for k, v in {var_name}.items()}}"
                )
                lines.append(f"{var_name} = solution_vars['{var_name}']")
        lines.append("")

        lines.append("max_violation = 0.0")
        lines.append("")

        # Check variable domain bounds
        lines.append("# Variable Domain Boundary Checks")
        for var_name, var in mir.variables.items():
            if var.type.lower() == "binary":
                lb = 0.0
                ub = 1.0
            else:
                lb = float(var.domain[0]) if var.domain[0] is not None else None
                ub = float(var.domain[1]) if var.domain[1] is not None else None

            if len(var.dim) == 0:
                if lb is not None:
                    lines.append(f"if {var_name} < {lb}: max_violation = max(max_violation, {lb} - {var_name})")
                if ub is not None:
                    lines.append(f"if {var_name} > {ub}: max_violation = max(max_violation, {var_name} - {ub})")
            else:
                lines.append(f"for _val in {var_name}.values():")
                if lb is not None:
                    lines.append(f"    if _val < {lb}: max_violation = max(max_violation, {lb} - _val)")
                if ub is not None:
                    lines.append(f"    if _val > {ub}: max_violation = max(max_violation, _val - {ub})")
        lines.append("")

        # Check constraints substitution
        if mir.constraints:
            lines.append("# Explicit Constraint Mathematical Residuals")
            for c in mir.constraints:
                lhs, rhs, op = _parse_constraint_sides(c.expression, c.sense)
                lhs_verif = _convert_sum_expression(lhs, sum_func="sum")
                rhs_verif = _convert_sum_expression(rhs, sum_func="sum")

                if not c.foreach:
                    lines.append(f"# Constraint verification: {c.name}")
                    lines.append(f"_lhs_val = {lhs_verif}")
                    lines.append(f"_rhs_val = {rhs_verif}")
                    if op == "<=":
                        lines.append("_viol = max(0.0, _lhs_val - _rhs_val)")
                    elif op == ">=":
                        lines.append("_viol = max(0.0, _rhs_val - _lhs_val)")
                    else:
                        lines.append("_viol = abs(_lhs_val - _rhs_val)")
                    lines.append("if _viol > max_violation: max_violation = _viol")
                else:
                    lines.append(f"# Constraint verification: {c.name}")
                    bindings = [_parse_foreach_item(item, mir, c.expression) for item in c.foreach]
                    indent = ""
                    for loop_var, set_name in bindings:
                        lines.append(f"{indent}for {loop_var} in {set_name}:")
                        indent += "    "
                    lines.append(f"{indent}_lhs_val = {lhs_verif}")
                    lines.append(f"{indent}_rhs_val = {rhs_verif}")
                    if op == "<=":
                        lines.append(f"{indent}_viol = max(0.0, _lhs_val - _rhs_val)")
                    elif op == ">=":
                        lines.append(f"{indent}_viol = max(0.0, _rhs_val - _lhs_val)")
                    else:
                        lines.append(f"{indent}_viol = abs(_lhs_val - _rhs_val)")
                    lines.append(f"{indent}if _viol > max_violation: max_violation = _viol")
            lines.append("")

        # 10. Final metrics reporting
        lines.append("max_residual = max(0.0, max_violation)")
        lines.append("feasibility_status = 'feasible' if max_residual <= 1e-5 else 'infeasible'")
        lines.append("")
        lines.append("print(f'solver_status: {solver_status}')")
        lines.append("print(f'objective_value: {obj_val:.6f}')")
        lines.append("print(f'max_residual: {max_residual:.6e}')")
        lines.append("print(f'feasibility_status: {feasibility_status}')")
        lines.append("")

        return "\n".join(lines)

    # -------------------------------------------------------------------------
    # SciPy Backend Code Generator
    # -------------------------------------------------------------------------

    def _compile_scipy(self, mir: MathematicalIR) -> str:
        """Generate executable SciPy optimization code with independent verification."""
        lines: List[str] = []

        lines.append('"""')
        lines.append(f"Auto-generated SciPy Optimization Script for MathematicalIR Problem: {mir.problem_id}")
        lines.append(f"Problem Classification: {mir.problem_type}")
        lines.append("Generated by: MathModel-MultiAgentSystem (MIRCompiler)")
        lines.append('"""')
        lines.append("")
        lines.append("import numpy as np")
        lines.append("import scipy.optimize")
        lines.append("")

        # Sets
        if mir.sets:
            lines.append("# Sets")
            for set_name, set_items in mir.sets.items():
                lines.append(f"{set_name} = {repr(list(set_items))}")
            lines.append("")

        # Parameters
        if mir.parameters:
            lines.append("# Parameters")
            for param_name, param in mir.parameters.items():
                lines.append(_format_parameter(param_name, param, mir.sets))
            lines.append("")

        # Variables unpacking definition
        # Flatten all variables into a 1D vector mapping
        lines.append("# Variable Index Mapping")
        var_order: List[str] = list(mir.variables.keys())
        offset = 0
        var_bounds: List[Tuple[Optional[float], Optional[float]]] = []
        x0_vals: List[float] = []

        unpack_lines: List[str] = []
        unpack_lines.append("def _unpack_variables(x_vec):")
        unpack_lines.append("    _d = {}")

        for var_name in var_order:
            var = mir.variables[var_name]
            lb = float(var.domain[0]) if var.domain[0] is not None else None
            ub = float(var.domain[1]) if var.domain[1] is not None else None

            if len(var.dim) == 0:
                unpack_lines.append(f"    _d['{var_name}'] = x_vec[{offset}]")
                var_bounds.append((lb, ub))
                # Initial guess
                if lb is not None and ub is not None:
                    init_guess = (lb + ub) / 2.0
                elif lb is not None:
                    init_guess = max(1.0, lb + 1.0)
                elif ub is not None:
                    init_guess = min(1.0, ub - 1.0)
                else:
                    init_guess = 1.0
                x0_vals.append(init_guess)
                offset += 1
            elif len(var.dim) == 1:
                s_name = var.dim[0]
                s_items = mir.sets.get(s_name, [])
                unpack_lines.append(f"    _d['{var_name}'] = {{}}")
                for s_item in s_items:
                    unpack_lines.append(f"    _d['{var_name}'][{repr(s_item)}] = x_vec[{offset}]")
                    var_bounds.append((lb, ub))
                    init_guess = (lb + ub) / 2.0 if lb is not None and ub is not None else 1.0
                    x0_vals.append(init_guess)
                    offset += 1
            else:
                all_dim_sets = [mir.sets.get(d, []) for d in var.dim]
                unpack_lines.append(f"    _d['{var_name}'] = {{}}")
                for combo in itertools.product(*all_dim_sets):
                    unpack_lines.append(f"    _d['{var_name}'][{repr(combo)}] = x_vec[{offset}]")
                    var_bounds.append((lb, ub))
                    init_guess = (lb + ub) / 2.0 if lb is not None and ub is not None else 1.0
                    x0_vals.append(init_guess)
                    offset += 1

        unpack_lines.append("    return _d")
        lines.extend(unpack_lines)
        lines.append("")

        # Objective function
        obj_expr_converted = _convert_sum_expression(mir.objective.expression, sum_func="sum")
        lines.append("def _objective_func(x_vec):")
        lines.append("    _vars = _unpack_variables(x_vec)")
        for var_name in var_order:
            lines.append(f"    {var_name} = _vars['{var_name}']")
        if mir.objective.sense.lower() == "maximize":
            lines.append(f"    return -({obj_expr_converted})")
        else:
            lines.append(f"    return ({obj_expr_converted})")
        lines.append("")

        # Constraints
        lines.append("scipy_constraints = []")
        for idx, c in enumerate(mir.constraints):
            lhs, rhs, op = _parse_constraint_sides(c.expression, c.sense)
            lhs_c = _convert_sum_expression(lhs, sum_func="sum")
            rhs_c = _convert_sum_expression(rhs, sum_func="sum")

            if not c.foreach:
                # SciPy ineq constraint represents g(x) >= 0
                if op == "<=":
                    con_expr = f"({rhs_c}) - ({lhs_c})"
                    con_type = "ineq"
                elif op == ">=":
                    con_expr = f"({lhs_c}) - ({rhs_c})"
                    con_type = "ineq"
                else:
                    con_expr = f"({lhs_c}) - ({rhs_c})"
                    con_type = "eq"

                fn_name = f"_constraint_{idx}"
                lines.append(f"def {fn_name}(x_vec):")
                lines.append("    _vars = _unpack_variables(x_vec)")
                for var_name in var_order:
                    lines.append(f"    {var_name} = _vars['{var_name}']")
                lines.append(f"    return {con_expr}")
                lines.append(f"scipy_constraints.append({{'type': '{con_type}', 'fun': {fn_name}}})")
            else:
                bindings = [_parse_foreach_item(item, mir, c.expression) for item in c.foreach]
                for_loops = " ".join(f"for {b[0]} in {b[1]}" for b in bindings)
                # Multi-constraint closure generator
                lines.append(f"# Constraint generator for {c.name}")
                if op == "<=":
                    con_expr = f"({rhs_c}) - ({lhs_c})"
                    con_type = "ineq"
                elif op == ">=":
                    con_expr = f"({lhs_c}) - ({rhs_c})"
                    con_type = "ineq"
                else:
                    con_expr = f"({lhs_c}) - ({rhs_c})"
                    con_type = "eq"

                # Helper closure
                lines.append(f"def _make_con_{idx}({', '.join(b[0] for b in bindings)}):")
                lines.append(f"    def _con(x_vec):")
                lines.append("        _vars = _unpack_variables(x_vec)")
                for var_name in var_order:
                    lines.append(f"        {var_name} = _vars['{var_name}']")
                lines.append(f"        return {con_expr}")
                lines.append(f"    return _con")
                loop_call = ", ".join(b[0] for b in bindings)
                lines.append(
                    f"for {loop_call} in itertools.product({', '.join(b[1] for b in bindings)}):"
                )
                lines.append(
                    f"    scipy_constraints.append({{'type': '{con_type}', 'fun': _make_con_{idx}({loop_call})}})"
                )
        lines.append("")

        # Bounds and initial guess
        lines.append(f"bounds = {repr(var_bounds)}")
        lines.append(f"x0 = np.array({repr(x0_vals)}, dtype=float)")
        lines.append("")

        # Solve
        lines.append("res = scipy.optimize.minimize(")
        lines.append("    _objective_func,")
        lines.append("    x0,")
        lines.append("    bounds=bounds,")
        lines.append("    constraints=scipy_constraints,")
        lines.append("    method='SLSQP'")
        lines.append(")")
        lines.append("")
        lines.append("solver_status = 'Optimal' if res.success else 'Failed'")
        if mir.objective.sense.lower() == "maximize":
            lines.append("obj_val = -float(res.fun)")
        else:
            lines.append("obj_val = float(res.fun)")
        lines.append("")

        # Independent Solution Verification
        lines.append("# ==============================================================================")
        lines.append("# Independent Solution Verification (Zero Blind Trust Protocol)")
        lines.append("# ==============================================================================")
        lines.append("solution_vars = _unpack_variables(res.x)")
        for var_name in var_order:
            lines.append(f"{var_name} = solution_vars['{var_name}']")
        lines.append("")
        lines.append("max_violation = 0.0")
        lines.append("")

        # Domain bounds check
        for var_name in var_order:
            var = mir.variables[var_name]
            lb = float(var.domain[0]) if var.domain[0] is not None else None
            ub = float(var.domain[1]) if var.domain[1] is not None else None

            if len(var.dim) == 0:
                if lb is not None:
                    lines.append(f"if {var_name} < {lb}: max_violation = max(max_violation, {lb} - {var_name})")
                if ub is not None:
                    lines.append(f"if {var_name} > {ub}: max_violation = max(max_violation, {var_name} - {ub})")
            else:
                lines.append(f"for _val in {var_name}.values():")
                if lb is not None:
                    lines.append(f"    if _val < {lb}: max_violation = max(max_violation, {lb} - _val)")
                if ub is not None:
                    lines.append(f"    if _val > {ub}: max_violation = max(max_violation, _val - {ub})")
        lines.append("")

        # Constraints verification
        for c in mir.constraints:
            lhs, rhs, op = _parse_constraint_sides(c.expression, c.sense)
            lhs_v = _convert_sum_expression(lhs, sum_func="sum")
            rhs_v = _convert_sum_expression(rhs, sum_func="sum")

            if not c.foreach:
                lines.append(f"# Verify constraint: {c.name}")
                lines.append(f"_lhs_val = {lhs_v}")
                lines.append(f"_rhs_val = {rhs_v}")
                if op == "<=":
                    lines.append("_viol = max(0.0, _lhs_val - _rhs_val)")
                elif op == ">=":
                    lines.append("_viol = max(0.0, _rhs_val - _lhs_val)")
                else:
                    lines.append("_viol = abs(_lhs_val - _rhs_val)")
                lines.append("if _viol > max_violation: max_violation = _viol")
            else:
                lines.append(f"# Verify constraint: {c.name}")
                bindings = [_parse_foreach_item(item, mir, c.expression) for item in c.foreach]
                indent = ""
                for loop_var, set_name in bindings:
                    lines.append(f"{indent}for {loop_var} in {set_name}:")
                    indent += "    "
                lines.append(f"{indent}_lhs_val = {lhs_v}")
                lines.append(f"{indent}_rhs_val = {rhs_v}")
                if op == "<=":
                    lines.append(f"{indent}_viol = max(0.0, _lhs_val - _rhs_val)")
                elif op == ">=":
                    lines.append(f"{indent}_viol = max(0.0, _rhs_val - _lhs_val)")
                else:
                    lines.append(f"{indent}_viol = abs(_lhs_val - _rhs_val)")
                lines.append(f"{indent}if _viol > max_violation: max_violation = _viol")
        lines.append("")

        lines.append("max_residual = max(0.0, max_violation)")
        lines.append("feasibility_status = 'feasible' if max_residual <= 1e-5 else 'infeasible'")
        lines.append("")
        lines.append("print(f'solver_status: {solver_status}')")
        lines.append("print(f'objective_value: {obj_val:.6f}')")
        lines.append("print(f'max_residual: {max_residual:.6e}')")
        lines.append("print(f'feasibility_status: {feasibility_status}')")
        lines.append("")

        return "\n".join(lines)
