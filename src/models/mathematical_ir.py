"""
Mathematical Intermediate Representation (Mathematical IR, MIR)
================================================================

Defines strongly-typed data models for the mathematical modeling intermediate
representation, separating problem formulation from concrete solver code.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple, Union
from pydantic import BaseModel, Field, field_validator, model_validator


class VariableDef(BaseModel):
    """
    Decision variable definition in Mathematical IR.
    """
    name: str = Field(default="", description="Unique variable name")
    type: Literal["continuous", "integer", "binary"] = Field(
        default="continuous",
        description="Variable domain category"
    )
    domain: Tuple[Optional[float], Optional[float]] = Field(
        default=(None, None),
        description="Lower and upper numerical bounds [lower, upper], where None represents infinity"
    )
    unit: Optional[str] = Field(
        default=None,
        description="Physical or business unit (e.g., 'count', 'USD', 'meter')"
    )
    dim: List[str] = Field(
        default_factory=list,
        description="Index set dimensions over which this variable is defined"
    )
    description: str = Field(
        default="",
        description="Human-readable business/modeling explanation"
    )

    @field_validator("domain", mode="before")
    @classmethod
    def parse_domain(cls, v: Any) -> Tuple[Optional[float], Optional[float]]:
        if v is None:
            return (None, None)
        if isinstance(v, (list, tuple)):
            if len(v) == 0:
                return (None, None)
            if len(v) == 2:
                lb = float(v[0]) if v[0] is not None else None
                ub = float(v[1]) if v[1] is not None else None
                return (lb, ub)
            raise ValueError(f"Domain must have 2 elements [lower, upper], got {v}")
        raise ValueError(f"Invalid domain format: {v}")


class ParameterDef(BaseModel):
    """
    Input parameter / constant definition in Mathematical IR.
    """
    name: Optional[str] = Field(default=None, description="Unique parameter name")
    dim: List[str] = Field(
        default_factory=list,
        description="Index set dimensions indexing this parameter"
    )
    unit: Optional[str] = Field(
        default=None,
        description="Physical or business unit (e.g., 'USD / count', 'kg')"
    )
    values: Optional[Any] = Field(
        default=None,
        description="Numerical scalar, vector, or tensor data values"
    )
    description: Optional[str] = Field(
        default=None,
        description="Semantic description of this input parameter"
    )


class ConstraintDef(BaseModel):
    """
    Mathematical constraint definition.
    """
    name: str = Field(description="Unique identifier for the constraint")
    expression: str = Field(
        description="Mathematical equation/inequality string (e.g. 'sum_{j in J} flow[i,j] <= supply[i]')"
    )
    sense: Literal["<=", ">=", "=="] = Field(
        default="<=",
        description="Inequality or equality sense"
    )
    foreach: List[str] = Field(
        default_factory=list,
        description="Index quantifier iterating over sets (e.g. ['origins'] or ['i in origins'])"
    )
    rationale: str = Field(
        default="",
        description="Engineering or domain rationale behind this constraint"
    )


class ObjectiveDef(BaseModel):
    """
    Optimization objective function definition.
    """
    sense: Literal["minimize", "maximize"] = Field(
        default="minimize",
        description="Optimization direction"
    )
    target: str = Field(
        description="Semantic name of the objective metric (e.g. 'total_transportation_cost')"
    )
    expression: str = Field(
        description="Mathematical algebraic expression of the objective function"
    )
    unit: Optional[str] = Field(
        default=None,
        description="Expected unit of the evaluated objective value (e.g. 'USD')"
    )


class MathematicalIR(BaseModel):
    """
    Mathematical Intermediate Representation (MIR) Container.
    Captures complete structured optimization/mathematical modeling problems.
    """
    ir_version: str = Field(default="2.0", description="MIR specification version")
    problem_id: str = Field(description="Unique benchmark or modeling problem ID")
    problem_type: str = Field(
        default="linear_programming",
        description="Classification (e.g., linear_programming, mixed_integer_linear_programming, nonlinear_programming)"
    )
    sets: Dict[str, List[str]] = Field(
        default_factory=dict,
        description="Declared discrete index sets mapping set name to element identifiers"
    )
    parameters: Dict[str, ParameterDef] = Field(
        default_factory=dict,
        description="Named input parameters and constant tensors"
    )
    variables: Dict[str, VariableDef] = Field(
        default_factory=dict,
        description="Named decision variables"
    )
    objective: ObjectiveDef = Field(
        description="Primary optimization objective"
    )
    constraints: List[ConstraintDef] = Field(
        default_factory=list,
        description="System of mathematical constraints"
    )
    assumptions: List[str] = Field(
        default_factory=list,
        description="Explicit domain assumptions and boundary conditions"
    )

    @model_validator(mode="after")
    def sync_variable_and_parameter_names(self) -> MathematicalIR:
        """
        Synchronize dictionary keys into .name attributes for variables and parameters,
        and assign default bounds for binary variables if unspecified.
        """
        for key, var in self.variables.items():
            if not var.name:
                var.name = key
            if var.type == "binary" and var.domain == (None, None):
                var.domain = (0.0, 1.0)

        for key, param in self.parameters.items():
            if not param.name:
                param.name = key

        return self

    def to_dict(self) -> Dict[str, Any]:
        """Convert MIR instance to standard Python dictionary."""
        return self.model_dump()

    def to_json(self, indent: int = 2) -> str:
        """Serialize MIR instance to JSON string."""
        return self.model_dump_json(indent=indent)

    def save_json(self, path: Union[str, Path], indent: int = 2) -> None:
        """Save MIR instance to a JSON file on disk."""
        target_path = Path(path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        with open(target_path, "w", encoding="utf-8") as f:
            f.write(self.to_json(indent=indent))

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> MathematicalIR:
        """Instantiate MathematicalIR from a Python dictionary."""
        return cls.model_validate(data)

    @classmethod
    def from_json(cls, json_str: str) -> MathematicalIR:
        """Instantiate MathematicalIR from a JSON string."""
        return cls.model_validate_json(json_str)

    @classmethod
    def from_file(cls, path: Union[str, Path]) -> MathematicalIR:
        """Load and instantiate MathematicalIR from a JSON file."""
        target_path = Path(path)
        with open(target_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return cls.from_dict(data)
