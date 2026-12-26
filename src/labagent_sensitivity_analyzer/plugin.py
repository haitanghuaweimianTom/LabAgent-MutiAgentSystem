"""SensitivityAnalyzerPlugin - Automated Parameter Sensitivity and Robustness Analysis.

In mathematical modeling (MCM/ICM) and operations research, a single-point
optimal solution is incomplete without sensitivity and robustness verification.
This plugin systematically scans perturbations across critical model parameters
(such as unit costs, station demands, resource capacities, or RHS bounds),
measures objective response curves, evaluates elasticity coefficients,
determines parameter sensitivity tiers, and produces publication-ready
Markdown tables and LaTeX booktabs summaries.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from labagent.plugin import Context

logger = logging.getLogger(__name__)

# Heuristic keywords for ranking sensitivity parameter importance
_PARAM_PRIORITY_KEYWORDS = [
    "cost", "demand", "supply", "price", "profit",
    "cap", "capacity", "rhs", "budget", "weight",
    "rate", "limit", "penalty", "threshold"
]


def _is_numeric(val: Any) -> bool:
    """Check if value is a scalar number (excluding bool)."""
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _perturb_value(val: Any, delta: float) -> Any:
    """Recursively perturb scalar, list, or dict numerical values by (1 + delta)."""
    if _is_numeric(val):
        new_v = float(val) * (1.0 + delta)
        # Keep int if original was int and delta produces whole number
        if isinstance(val, int) and abs(round(new_v) - new_v) < 1e-9:
            return int(round(new_v))
        return new_v
    elif isinstance(val, list):
        return [_perturb_value(elem, delta) for elem in val]
    elif isinstance(val, tuple):
        return tuple(_perturb_value(elem, delta) for elem in val)
    elif isinstance(val, dict):
        return {k: _perturb_value(v, delta) for k, v in val.items()}
    return copy.deepcopy(val)


def _format_value_preview(val: Any, max_len: int = 24) -> str:
    """Compact string representation for tables."""
    if _is_numeric(val):
        return f"{float(val):.4g}"
    if isinstance(val, (list, tuple)):
        preview = f"[{', '.join(str(_format_value_preview(x, 6)) for x in val[:3])}"
        if len(val) > 3:
            preview += f", ...+{len(val) - 3}]"
        else:
            preview += "]"
        return preview if len(preview) <= max_len else preview[:max_len - 3] + "..."
    if isinstance(val, dict):
        return f"dict({len(val)} keys)"
    s = str(val)
    return s if len(s) <= max_len else s[:max_len - 3] + "..."


def _latex_escape(text: str) -> str:
    """Escape LaTeX special characters."""
    special = {
        "\\": r"\textbackslash{}",
        "_": r"\_",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "&": r"\&",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    pattern = re.compile("|".join(re.escape(k) for k in special.keys()))
    return pattern.sub(lambda m: special[m.group(0)], str(text))


@dataclass
class SensitivityDataPoint:
    perturbation: float
    param_value: Any
    objective_value: Optional[float]
    delta_objective: Optional[float] = None
    rel_change_obj: Optional[float] = None
    elasticity: Optional[float] = None
    status: str = "Optimal"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ParameterSensitivityResult:
    param_name: str
    base_value: Any
    points: List[SensitivityDataPoint] = field(default_factory=list)
    avg_elasticity: float = 0.0
    max_elasticity: float = 0.0
    sensitivity_level: str = "Robust / Insensitive"
    interpretation: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "param_name": self.param_name,
            "base_value": self.base_value,
            "points": [p.to_dict() for p in self.points],
            "avg_elasticity": self.avg_elasticity,
            "max_elasticity": self.max_elasticity,
            "sensitivity_level": self.sensitivity_level,
            "interpretation": self.interpretation,
        }


def _classify_sensitivity(avg_elasticity: float) -> str:
    """Classify sensitivity level based on average absolute elasticity."""
    if avg_elasticity >= 1.0:
        return "Highly Sensitive"
    elif avg_elasticity >= 0.2:
        return "Moderately Sensitive"
    else:
        return "Robust / Insensitive"


def _generate_interpretation(param_name: str, level: str, avg_e: float, max_e: float) -> str:
    """Generate professional operations research interpretation narrative."""
    if level == "Highly Sensitive":
        return (
            f"Objective reacts with superlinear or direct unit-elastic behavior (avg |E|={avg_e:.3f}, max |E|={max_e:.3f}). "
            f"Parameter '{param_name}' represents a critical bottleneck. High-precision forecasting and strategic safety buffers are advised."
        )
    elif level == "Moderately Sensitive":
        return (
            f"Objective exhibits sub-linear response to variations in '{param_name}' (avg |E|={avg_e:.3f}). "
            f"The system provides partial damping against parameter noise, with moderate vulnerability."
        )
    else:
        return (
            f"The optimization outcome is resilient against perturbations in '{param_name}' (avg |E|={avg_e:.3f} < 0.20). "
            f"Standard operational tolerances provide sufficient stability without dynamic hedging."
        )


def _build_markdown_summary_table(results: Dict[str, ParameterSensitivityResult]) -> str:
    """Construct Markdown summary table."""
    lines = [
        "| Parameter | Base Value | Perturbation Range | Avg Elasticity ($\\bar{E}$) | Max Elasticity ($E_{\\max}$) | Sensitivity Level |",
        "| :--- | :--- | :--- | :---: | :---: | :--- |",
    ]
    for name, res in results.items():
        base_str = _format_value_preview(res.base_value)
        lines.append(
            f"| `{name}` | `{base_str}` | `[-20%, +20%]` | `{res.avg_elasticity:.4f}` | `{res.max_elasticity:.4f}` | **{res.sensitivity_level}** |"
        )
    return "\n".join(lines)


def _build_markdown_detailed_table(results: Dict[str, ParameterSensitivityResult]) -> str:
    """Construct detailed Markdown response table across perturbation points."""
    lines = [
        "| Parameter | Perturbation ($\\delta$) | Perturbed Value | Objective ($y_\\delta$) | $\\Delta y / y_0$ | Elasticity ($E$) | Status |",
        "| :--- | :---: | :--- | :---: | :---: | :---: | :---: |",
    ]
    for name, res in results.items():
        for pt in res.points:
            delta_pct = f"{pt.perturbation * 100:+.1f}%"
            val_str = _format_value_preview(pt.param_value)
            if pt.objective_value is not None:
                obj_str = f"{pt.objective_value:.4f}"
                rel_str = f"{pt.rel_change_obj * 100:+.2f}%" if pt.rel_change_obj is not None else "0.00%"
                elast_str = f"{pt.elasticity:.4f}" if pt.elasticity is not None else "0.0000"
            else:
                obj_str = "N/A"
                rel_str = "N/A"
                elast_str = "N/A"
            lines.append(
                f"| `{name}` | {delta_pct} | `{val_str}` | {obj_str} | {rel_str} | {elast_str} | {pt.status} |"
            )
    return "\n".join(lines)


def _build_latex_table(results: Dict[str, ParameterSensitivityResult]) -> str:
    """Construct standard LaTeX booktabs table for paper publication."""
    lines = [
        r"\begin{table}[htbp]",
        r"\centering",
        r"\caption{Parameter Sensitivity and Elasticity Analysis}",
        r"\label{tab:sensitivity_analysis}",
        r"\begin{tabular}{lccccc}",
        r"\toprule",
        r"\textbf{Parameter} & \textbf{Base Val} & \textbf{Perturbation} & \textbf{Avg Elasticity} $\bar{E}$ & \textbf{Max Elasticity} $E_{\max}$ & \textbf{Sensitivity Level} \\",
        r"\midrule",
    ]
    for name, res in results.items():
        p_name = _latex_escape(name)
        base_str = _latex_escape(_format_value_preview(res.base_value, max_len=14))
        level_str = _latex_escape(res.sensitivity_level)
        lines.append(
            f"{p_name} & {base_str} & $[-20\\%, +20\\%]$ & {res.avg_elasticity:.4f} & {res.max_elasticity:.4f} & {level_str} \\\\"
        )
    lines.extend([
        r"\bottomrule",
        r"\end{tabular}",
        r"\end{table}",
    ])
    return "\n".join(lines)


def _build_narrative(
    results: Dict[str, ParameterSensitivityResult],
    base_objective: Optional[float] = None
) -> str:
    """Generate complete academic discussion narrative."""
    if not results:
        return "No parameters evaluated for sensitivity analysis."

    sensitive = [r for r in results.values() if r.sensitivity_level == "Highly Sensitive"]
    moderate = [r for r in results.values() if r.sensitivity_level == "Moderately Sensitive"]
    robust = [r for r in results.values() if r.sensitivity_level == "Robust / Insensitive"]

    paragraphs = []
    base_info = f" with baseline objective $y_0 = {base_objective:.4f}$" if base_objective is not None else ""
    paragraphs.append(
        f"### 1. Robustness & Sensitivity Verification Summary\n\n"
        f"To ascertain model stability under uncertainty, a systematic parameter perturbation "
        f"sweep $\\delta \\in [-20\\%, +20\\%]$ was conducted{base_info}. "
        f"We evaluated {len(results)} primary model parameter(s) using the point elasticity metric "
        f"$E = \\frac{{\\Delta y / y_0}}{{\\Delta x / x_0}}$."
    )

    findings = []
    if sensitive:
        p_names = ", ".join(f"`{r.param_name}`" for r in sensitive)
        findings.append(
            f"- **High Sensitivity Bottlenecks ({p_names})**: "
            f"Exhibit average elasticities $\\ge 1.0$, indicating that external shocks or estimation errors "
            f"in these parameters propagate into proportional or amplified shifts in the optimal objective."
        )
    if moderate:
        p_names = ", ".join(f"`{r.param_name}`" for r in moderate)
        findings.append(
            f"- **Moderate Sensitivity Factors ({p_names})**: "
            f"Demonstrate sub-linear elasticities ($0.20 \\le \\bar{{E}} < 1.0$), reflecting controlled sensitivity "
            f"where the mathematical structure provides partial internal absorption."
        )
    if robust:
        p_names = ", ".join(f"`{r.param_name}`" for r in robust)
        findings.append(
            f"- **Robust & Insensitive Parameters ({p_names})**: "
            f"Show minimal elasticity ($\\bar{{E}} < 0.20$), confirming that the system is resilient "
            f"against localized data imprecision and variations in these inputs."
        )

    paragraphs.append("\n".join(findings))

    paragraphs.append(
        "### 2. Operational & Policy Implications\n\n"
        "Decision-makers should allocate monitoring resources hierarchically: parameters classified as "
        "**Highly Sensitive** require high-fidelity telemetry, dynamic tracking, and conservative safety margins. "
        "Conversely, parameters within the **Robust** tier do not warrant expensive calibration, "
        "demonstrating strong intrinsic resilience in the model formulation."
    )

    return "\n\n".join(paragraphs)


class SensitivityAnalyzerPlugin:
    """Sensitivity Analyzer Plugin for MathModel-MultiAgentSystem.

    Executes automated parameter grid perturbation analysis, evaluates
    solver elasticity, generates structured Markdown/LaTeX tables, and
    emits bus events.
    """

    name = "sensitivity_analyzer"
    inject: List[str] = []

    def __init__(
        self,
        perturbation_grid: Optional[List[float]] = None,
        out_dir: Optional[Union[Path, str]] = None,
        timeout_s: int = 30,
        python_bin: Optional[str] = None,
        backend: str = "auto",
        max_params: int = 5,
    ) -> None:
        if perturbation_grid is None:
            self.perturbation_grid: List[float] = [-0.20, -0.10, 0.0, 0.10, 0.20]
        else:
            self.perturbation_grid = sorted(perturbation_grid)

        self._out_dir = Path(out_dir) if out_dir else None
        self._timeout_s = timeout_s
        self._python = python_bin or sys.executable
        self._backend = backend
        self._max_params = max_params
        self._ctx: Optional[Context] = None
        self.last_result: Optional[Dict[str, Any]] = None
        self.history: List[Dict[str, Any]] = []

    def setup(self, ctx: Context) -> None:
        """Register event bus listeners."""
        self._ctx = ctx
        if self._out_dir:
            self._out_dir.mkdir(parents=True, exist_ok=True)

        ctx.on("step/end", lambda p: self._on_step_end(p))
        ctx.on("session/end", lambda p: self._on_session_end(p))
        logger.info(
            "sensitivity_analyzer plugin ready (grid=%s, out_dir=%s)",
            self.perturbation_grid, self._out_dir
        )

    def _on_step_end(self, payload: Dict[str, Any]) -> None:
        """Handle step/end event: if MIR or parameters are present, trigger analysis."""
        if not isinstance(payload, dict):
            return

        has_mir = "mir" in payload or "mathematical_ir" in payload
        has_params = "parameters" in payload or "sensitivity" in payload
        has_eval = "eval_fn" in payload

        if not (has_mir or has_params or has_eval):
            return

        try:
            run_id = str(payload.get("run_id") or "step_run")
            mir = payload.get("mir") or payload.get("mathematical_ir")
            parameters = payload.get("parameters")
            param_names = payload.get("param_names")
            eval_fn = payload.get("eval_fn")
            base_objective = payload.get("objective_value") or payload.get("base_objective")

            result = self.run_sensitivity_analysis(
                mir=mir,
                parameters=parameters,
                param_names=param_names,
                eval_fn=eval_fn,
                base_objective=base_objective,
                run_id=run_id,
            )

            if self._ctx:
                self._ctx.emit("sensitivity/result", result)

        except Exception as e:
            logger.error("sensitivity_analyzer failed in _on_step_end: %s", e, exc_info=True)

    def _on_session_end(self, payload: Dict[str, Any]) -> None:
        """Handle session/end event: persist JSON and Markdown reports if out_dir is configured."""
        if not self.last_result:
            return

        target_dir = self._out_dir
        if target_dir is None:
            if payload.get("out_dir"):
                target_dir = Path(payload["out_dir"])
            elif payload.get("work_dir"):
                target_dir = Path(payload["work_dir"]) / ".sensitivity"

        json_path: Optional[Path] = None
        report_path: Optional[Path] = None

        if target_dir:
            target_dir = Path(target_dir)
            target_dir.mkdir(parents=True, exist_ok=True)

            json_path = target_dir / "sensitivity_analysis.json"
            report_path = target_dir / "sensitivity_report.md"

            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(self.last_result, f, indent=2, ensure_ascii=False)

            report_content = self.build_report_md(self.last_result)
            with open(report_path, "w", encoding="utf-8") as f:
                f.write(report_content)

            logger.info("sensitivity_analyzer: saved artifacts to %s", target_dir)

        if self._ctx:
            self._ctx.emit("sensitivity/summary", {
                "run_id": self.last_result.get("run_id"),
                "status": "success",
                "json_path": str(json_path) if json_path else None,
                "report_path": str(report_path) if report_path else None,
                "parameters_count": len(self.last_result.get("parameters", {})),
                "summary_table_md": self.last_result.get("summary_table_md", ""),
            })

    def _select_candidate_params(
        self,
        available_params: Dict[str, Any],
        requested_names: Optional[List[str]] = None
    ) -> List[str]:
        """Rank and filter candidate parameters to analyze."""
        if requested_names:
            return [name for name in requested_names if name in available_params]

        def _param_priority_score(name: str) -> int:
            lower = name.lower()
            score = 0
            for kw in _PARAM_PRIORITY_KEYWORDS:
                if kw in lower:
                    score += 10
            return score

        # Filter to those with valid numeric values
        valid_candidates = []
        for k, v in available_params.items():
            if _is_numeric(v) or (isinstance(v, (list, tuple)) and v and any(_is_numeric(x) for x in v)):
                valid_candidates.append(k)

        # Sort by priority score descending
        valid_candidates.sort(key=lambda x: _param_priority_score(x), reverse=True)
        return valid_candidates[: self._max_params]

    def _solve_mir_instance(self, mir_obj: Any) -> Tuple[Optional[float], str]:
        """Compile and execute a MathematicalIR instance via MIRCompiler."""
        try:
            try:
                from src.models.mir_compiler import MIRCompiler
            except ImportError:
                from models.mir_compiler import MIRCompiler

            compiler = MIRCompiler(default_backend=self._backend)
            code = compiler.compile(mir_obj, backend=self._backend)
        except Exception as e:
            logger.warning("MIR compilation failed: %s", e)
            return None, f"CompileError: {e}"

        try:
            proc = subprocess.run(
                [self._python, "-c", code],
                capture_output=True,
                text=True,
                timeout=self._timeout_s,
                env=os.environ.copy(),
            )
        except subprocess.TimeoutExpired:
            return None, f"Timeout ({self._timeout_s}s)"
        except Exception as e:
            return None, f"ExecutionError: {e}"

        if proc.returncode != 0:
            return None, f"ExitCode({proc.returncode})"

        # Parse solver output
        stdout = proc.stdout or ""
        solver_status = "Optimal"
        feasibility_status = "feasible"
        obj_val: Optional[float] = None

        for line in stdout.splitlines():
            line = line.strip()
            if line.startswith("solver_status:"):
                solver_status = line.split(":", 1)[1].strip()
            elif line.startswith("feasibility_status:"):
                feasibility_status = line.split(":", 1)[1].strip()
            elif line.startswith("objective_value:"):
                try:
                    obj_val = float(line.split(":", 1)[1].strip())
                except ValueError:
                    pass

        if feasibility_status.lower() == "infeasible":
            return None, "Infeasible"

        if obj_val is not None:
            return obj_val, solver_status

        return None, "NoObjectiveParsed"

    def run_sensitivity_analysis(
        self,
        mir: Optional[Union[Any, Dict[str, Any], str]] = None,
        parameters: Optional[Dict[str, Any]] = None,
        param_names: Optional[List[str]] = None,
        eval_fn: Optional[Callable[[Dict[str, Any]], float]] = None,
        base_objective: Optional[float] = None,
        run_id: str = "default_run",
    ) -> Dict[str, Any]:
        """Execute automated parameter sensitivity analysis.

        Args:
            mir: MathematicalIR instance, dict, or JSON string.
            parameters: Explicit parameter dictionary.
            param_names: List of specific parameter names to analyze.
            eval_fn: Optional fast re-evaluation function `f(params) -> float`.
            base_objective: Baseline objective value if already known.
            run_id: Run identifier.

        Returns:
            Structured dictionary containing results, summary, Markdown and LaTeX tables.
        """
        mir_obj = None
        base_params: Dict[str, Any] = {}

        if mir is not None:
            try:
                from src.models.mathematical_ir import MathematicalIR
            except ImportError:
                from models.mathematical_ir import MathematicalIR

            if isinstance(mir, MathematicalIR) or hasattr(mir, "parameters"):
                mir_obj = mir
            elif isinstance(mir, dict):
                mir_obj = MathematicalIR.from_dict(mir)
            elif isinstance(mir, str):
                mir_obj = MathematicalIR.from_json(mir)

            if mir_obj is not None and hasattr(mir_obj, "parameters"):
                for p_name, p_def in mir_obj.parameters.items():
                    val = getattr(p_def, "values", None) if hasattr(p_def, "values") else (
                        p_def.get("values") if isinstance(p_def, dict) else None
                    )
                    if val is not None:
                        base_params[p_name] = val

        if parameters:
            base_params.update(parameters)

        if not base_params:
            raise ValueError("No parameters available for sensitivity analysis (both mir and parameters empty)")

        target_param_names = self._select_candidate_params(base_params, param_names)
        if not target_param_names:
            raise ValueError(f"No valid numeric parameters found among candidates: {list(base_params.keys())}")

        # Determine base objective y0
        y0: Optional[float] = base_objective
        if y0 is None:
            if eval_fn is not None:
                y0 = float(eval_fn(copy.deepcopy(base_params)))
            elif mir_obj is not None:
                y0, base_status = self._solve_mir_instance(mir_obj)
                if y0 is None:
                    raise RuntimeError(f"Baseline MIR model solve failed: {base_status}")
            else:
                raise ValueError("Cannot evaluate base objective: provide base_objective, eval_fn, or mir")

        results: Dict[str, ParameterSensitivityResult] = {}

        # Scan each candidate parameter across perturbation grid
        for p_name in target_param_names:
            original_val = base_params[p_name]
            points: List[SensitivityDataPoint] = []

            for delta in self.perturbation_grid:
                # If delta is 0, reuse base objective
                if abs(delta) < 1e-9 and y0 is not None:
                    pt = SensitivityDataPoint(
                        perturbation=0.0,
                        param_value=copy.deepcopy(original_val),
                        objective_value=y0,
                        delta_objective=0.0,
                        rel_change_obj=0.0,
                        elasticity=0.0,
                        status="Optimal",
                    )
                    points.append(pt)
                    continue

                perturbed_val = _perturb_value(original_val, delta)
                current_params = copy.deepcopy(base_params)
                current_params[p_name] = perturbed_val

                y_delta: Optional[float] = None
                status = "Optimal"

                if eval_fn is not None:
                    try:
                        y_delta = float(eval_fn(current_params))
                    except Exception as e:
                        y_delta = None
                        status = f"EvalError: {e}"
                elif mir_obj is not None:
                    mir_perturbed = mir_obj.model_copy(deep=True)
                    mir_perturbed.parameters[p_name].values = perturbed_val
                    y_delta, status = self._solve_mir_instance(mir_perturbed)
                else:
                    status = "NoEvaluator"

                # Calculate elasticity and deltas
                delta_obj = None
                rel_change_obj = None
                elasticity = None

                if y_delta is not None and y0 is not None:
                    delta_obj = y_delta - y0
                    if abs(y0) > 1e-12:
                        rel_change_obj = delta_obj / y0
                        elasticity = rel_change_obj / delta
                    else:
                        rel_change_obj = delta_obj
                        elasticity = delta_obj / delta

                points.append(
                    SensitivityDataPoint(
                        perturbation=round(delta, 4),
                        param_value=perturbed_val,
                        objective_value=y_delta,
                        delta_objective=delta_obj,
                        rel_change_obj=rel_change_obj,
                        elasticity=elasticity,
                        status=status,
                    )
                )

            # Calculate parameter summary metrics across non-zero points
            valid_elasticities = [
                abs(pt.elasticity)
                for pt in points
                if pt.elasticity is not None and abs(pt.perturbation) > 1e-9
            ]

            avg_e = sum(valid_elasticities) / len(valid_elasticities) if valid_elasticities else 0.0
            max_e = max(valid_elasticities) if valid_elasticities else 0.0
            level = _classify_sensitivity(avg_e)
            interp = _generate_interpretation(p_name, level, avg_e, max_e)

            results[p_name] = ParameterSensitivityResult(
                param_name=p_name,
                base_value=original_val,
                points=points,
                avg_elasticity=avg_e,
                max_elasticity=max_e,
                sensitivity_level=level,
                interpretation=interp,
            )

        # Build Markdown and LaTeX deliverables
        summary_md_table = _build_markdown_summary_table(results)
        detailed_md_table = _build_markdown_detailed_table(results)
        latex_table = _build_latex_table(results)
        narrative_text = _build_narrative(results, base_objective=y0)

        output: Dict[str, Any] = {
            "run_id": run_id,
            "base_objective": y0,
            "perturbation_grid": self.perturbation_grid,
            "parameters": {k: v.to_dict() for k, v in results.items()},
            "summary_table_md": summary_md_table,
            "detailed_table_md": detailed_md_table,
            "latex_table": latex_table,
            "narrative_md": narrative_text,
            "status": "success",
        }

        self.last_result = output
        self.history.append(output)
        return output

    def build_report_md(self, result_dict: Optional[Dict[str, Any]] = None) -> str:
        """Compose complete markdown report containing tables, narrative and LaTeX snippet."""
        data = result_dict or self.last_result
        if not data:
            return "# Parameter Sensitivity Analysis Report\n\nNo analysis data collected."

        run_id = data.get("run_id", "default")
        base_obj = data.get("base_objective")
        base_str = f"{base_obj:.4f}" if base_obj is not None else "N/A"

        sections = [
            f"# Parameter Sensitivity and Robustness Analysis Report",
            f"**Run ID**: `{run_id}` | **Baseline Optimal Objective**: `{base_str}`\n",
            data.get("narrative_md", ""),
            "### 3. Summary Sensitivity Table\n",
            data.get("summary_table_md", ""),
            "\n### 4. Detailed Response by Perturbation Point\n",
            data.get("detailed_table_md", ""),
            "\n### 5. Publication-Ready LaTeX Table (Booktabs)\n",
            "```latex",
            data.get("latex_table", ""),
            "```\n",
        ]
        return "\n".join(sections)
