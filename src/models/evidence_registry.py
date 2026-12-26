"""
Scientific Evidence Provenance & Claim Graph Module
===================================================

Implements strongly-typed scientific evidence tracking, provenance graphs,
and claim verification for autonomous research and mathematical modeling systems.

Every quantitative and qualitative claim in a paper can be traced back to
experiment IDs, code versions, random seed lists, datasets, and literature quotes.
When experiments are rerun and metric values drift beyond defined tolerances,
the graph cascades the invalidation to mark affected claims as drifted, preventing
hallucinations and inconsistent numbers in generated papers.
"""

from __future__ import annotations

import json
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
from pydantic import BaseModel, Field


class EvidenceStatus(str, Enum):
    """Status of a scientific paper claim against its supporting evidence."""
    VERIFIED = "verified"
    UNVERIFIED = "unverified"
    DRIFTED = "drifted"
    REFUTED = "refuted"

    # Lowercase aliases for convenience
    verified = "verified"
    unverified = "unverified"
    drifted = "drifted"
    refuted = "refuted"


class ClaimType(str, Enum):
    """Categorical type of an assertion made in the scientific manuscript."""
    QUANTITATIVE_METRIC = "quantitative_metric"
    TREND_OBSERVATION = "trend_observation"
    COMPARATIVE_SUPERIORITY = "comparative_superiority"
    THEORETICAL_ASSERTION = "theoretical_assertion"

    # Lowercase aliases for convenience
    quantitative_metric = "quantitative_metric"
    trend_observation = "trend_observation"
    comparative_superiority = "comparative_superiority"
    theoretical_assertion = "theoretical_assertion"


class ExperimentEvidence(BaseModel):
    """
    Experimental run trace and metric output serving as empirical evidence.
    """
    experiment_id: str = Field(description="Unique experiment identifier (e.g., 'EXP-042')")
    dataset_name: str = Field(description="Name or identifier of the dataset used")
    metric_name: str = Field(description="Name of the measured metric (e.g., 'MSE', 'cost_reduction')")
    metric_value: float = Field(description="Observed point estimate or mean metric value")
    metric_std: Optional[float] = Field(default=None, description="Standard deviation across seeds or folds")
    p_value: Optional[float] = Field(default=None, description="Statistical significance p-value")
    confidence_interval: Optional[Tuple[float, float]] = Field(
        default=None, description="Confidence interval bounds (lower, upper)"
    )
    seeds: List[int] = Field(default_factory=list, description="Random seed list used for reproduction")
    git_commit: Optional[str] = Field(default=None, description="Git commit hash at time of run")
    script_path: Optional[str] = Field(default=None, description="Path to execution script")
    raw_output_snippet: Optional[str] = Field(default=None, description="Key log snippet or raw stdout extract")


class LiteratureEvidence(BaseModel):
    """
    Bibliographic reference and textual quotation supporting a claim.
    """
    bib_key: str = Field(description="BibTeX key or reference identifier")
    arxiv_id: Optional[str] = Field(default=None, description="arXiv ID if applicable")
    doi: Optional[str] = Field(default=None, description="Digital Object Identifier")
    title: str = Field(description="Title of cited paper or document")
    supported_section: Optional[str] = Field(default=None, description="Section or page in source literature")
    quote_snippet: Optional[str] = Field(default=None, description="Verbatim or summarized passage supporting claim")


class PaperClaim(BaseModel):
    """
    An assertion or finding presented in the paper that requires supporting evidence.
    """
    claim_id: str = Field(description="Unique claim identifier (e.g., 'CLAIM-001')")
    statement: str = Field(description="Natural language claim statement")
    claim_type: ClaimType = Field(description="Type of claim")
    paper_section: str = Field(description="Section of paper where claim appears (e.g., 'Results', 'Abstract')")
    evidence_status: EvidenceStatus = Field(
        default=EvidenceStatus.UNVERIFIED,
        description="Current verification status"
    )
    expected_value: Optional[float] = Field(
        default=None,
        description="Expected numerical value mentioned in claim (e.g., 12.5 for 12.5% reduction)"
    )
    tolerance: float = Field(
        default=0.05,
        description="Permissible tolerance (absolute or relative) before flagging value drift"
    )
    experiment_refs: List[str] = Field(
        default_factory=list,
        description="List of associated experiment IDs"
    )
    literature_refs: List[str] = Field(
        default_factory=list,
        description="List of associated literature bib_keys"
    )


def is_value_within_tolerance(actual: float, expected: float, tolerance: float) -> bool:
    """
    Check whether an actual metric value matches an expected value within tolerance.
    Supports both absolute tolerance: |actual - expected| <= tolerance
    and relative tolerance: |actual - expected| / |expected| <= tolerance (when expected != 0).
    """
    diff = abs(actual - expected)
    if diff <= tolerance:
        return True
    if expected != 0.0 and (diff / abs(expected)) <= tolerance:
        return True
    return False


class EvidenceGraph(BaseModel):
    """
    Evidence Registry and Claim-Evidence Graph.

    Maintains bidirectional traceability between paper claims, empirical experiment
    traces, and literature references. Supports automated claim verification,
    cascading drift detection on experiment reruns, and serialization.
    """
    claims: Dict[str, PaperClaim] = Field(default_factory=dict)
    experiments: Dict[str, ExperimentEvidence] = Field(default_factory=dict)
    literature: Dict[str, LiteratureEvidence] = Field(default_factory=dict)

    def add_claim(self, claim: PaperClaim) -> None:
        """Add or update a paper claim in the registry."""
        self.claims[claim.claim_id] = claim

    def add_experiment_evidence(self, evidence: ExperimentEvidence) -> None:
        """Add or update an experimental evidence record."""
        self.experiments[evidence.experiment_id] = evidence

    def add_literature_evidence(self, evidence: LiteratureEvidence) -> None:
        """Add or update a literature evidence record."""
        self.literature[evidence.bib_key] = evidence

    def link_claim_to_experiment(self, claim_id: str, experiment_id: str) -> None:
        """
        Link an existing claim to an existing experiment evidence entity.
        Raises KeyError if either ID is not registered.
        """
        if claim_id not in self.claims:
            raise KeyError(f"Claim '{claim_id}' not found in registry.")
        if experiment_id not in self.experiments:
            raise KeyError(f"Experiment evidence '{experiment_id}' not found in registry.")

        claim = self.claims[claim_id]
        if experiment_id not in claim.experiment_refs:
            claim.experiment_refs.append(experiment_id)

    def link_claim_to_literature(self, claim_id: str, bib_key: str) -> None:
        """
        Link an existing claim to an existing literature evidence entity.
        Raises KeyError if either ID is not registered.
        """
        if claim_id not in self.claims:
            raise KeyError(f"Claim '{claim_id}' not found in registry.")
        if bib_key not in self.literature:
            raise KeyError(f"Literature evidence '{bib_key}' not found in registry.")

        claim = self.claims[claim_id]
        if bib_key not in claim.literature_refs:
            claim.literature_refs.append(bib_key)

    def verify_claims(self) -> Dict[str, EvidenceStatus]:
        """
        Verify all registered claims against their associated evidence.

        Verification rules:
        1. If a claim has no valid linked experiment or literature evidence,
           status is marked as `unverified`.
        2. If `expected_value` is defined:
           - Requires at least one valid linked experiment. If none, status is `unverified`.
           - Checks all linked experiment evidence values: if any linked experiment's
             `metric_value` drifts outside `tolerance`, status is marked as `drifted`.
           - If all linked experiments are within tolerance, status is marked as `verified`.
        3. If `expected_value` is not defined:
           - As long as valid experiment or literature evidence is linked, marked as `verified`.

        Returns:
            Dictionary mapping claim_id to its resulting EvidenceStatus.
        """
        results: Dict[str, EvidenceStatus] = {}

        for claim_id, claim in self.claims.items():
            valid_exps = [self.experiments[eid] for eid in claim.experiment_refs if eid in self.experiments]
            valid_lits = [self.literature[bkey] for bkey in claim.literature_refs if bkey in self.literature]

            # Case 1: No valid evidence linked whatsoever
            if not valid_exps and not valid_lits:
                claim.evidence_status = EvidenceStatus.UNVERIFIED
                results[claim_id] = claim.evidence_status
                continue

            # Case 2: Numerical assertion with expected_value
            if claim.expected_value is not None:
                if not valid_exps:
                    # Expected numerical evidence from experiments, but no valid experiment linked
                    claim.evidence_status = EvidenceStatus.UNVERIFIED
                else:
                    # Check whether experiment metrics comply with expected value
                    drifted = False
                    for exp in valid_exps:
                        if not is_value_within_tolerance(exp.metric_value, claim.expected_value, claim.tolerance):
                            drifted = True
                            break

                    if drifted:
                        claim.evidence_status = EvidenceStatus.DRIFTED
                    else:
                        claim.evidence_status = EvidenceStatus.VERIFIED
            else:
                # Case 3: Qualitative / Trend / Theoretical claim with valid evidence
                claim.evidence_status = EvidenceStatus.VERIFIED

            results[claim_id] = claim.evidence_status

        return results

    def on_experiment_updated(self, new_evidence: ExperimentEvidence) -> List[str]:
        """
        Handler triggered when an experiment is rerun or updated.
        Updates the evidence registry, cascades the check to all claims referencing
        the experiment_id, marks drifted claims, and returns the list of affected
        claim IDs (drifted or invalidated) to alert downstream paper revision components.

        Args:
            new_evidence: The updated ExperimentEvidence object.

        Returns:
            List of affected claim IDs that drifted or failed validation.
        """
        # Store or overwrite the experiment evidence
        self.experiments[new_evidence.experiment_id] = new_evidence

        affected_claim_ids: List[str] = []

        for claim_id, claim in self.claims.items():
            if new_evidence.experiment_id not in claim.experiment_refs:
                continue

            # Re-evaluate this claim
            if claim.expected_value is not None:
                if is_value_within_tolerance(new_evidence.metric_value, claim.expected_value, claim.tolerance):
                    claim.evidence_status = EvidenceStatus.VERIFIED
                else:
                    claim.evidence_status = EvidenceStatus.DRIFTED
                    affected_claim_ids.append(claim_id)
            else:
                # For non-numerical claims, check other experiments if any
                claim.evidence_status = EvidenceStatus.VERIFIED

        return affected_claim_ids

    def get_unsupported_claims(self) -> List[PaperClaim]:
        """
        Extract all claims that currently lack valid supporting evidence
        or are in an unverified status.

        Returns:
            List of unsupported PaperClaim objects.
        """
        unsupported: List[PaperClaim] = []
        for claim in self.claims.values():
            has_no_refs = (len(claim.experiment_refs) == 0 and len(claim.literature_refs) == 0)
            is_unverified = (claim.evidence_status == EvidenceStatus.UNVERIFIED)
            if has_no_refs or is_unverified:
                unsupported.append(claim)
        return unsupported

    def get_claim_provenance(self, claim_id: str) -> Dict[str, Any]:
        """
        Retrieve complete provenance trail for a claim, including linked experiment
        execution traces, random seeds, git commits, raw logs, and literature quotes.
        """
        if claim_id not in self.claims:
            raise KeyError(f"Claim '{claim_id}' not found in registry.")

        claim = self.claims[claim_id]
        linked_experiments = [
            self.experiments[eid].model_dump()
            for eid in claim.experiment_refs
            if eid in self.experiments
        ]
        linked_literature = [
            self.literature[bkey].model_dump()
            for bkey in claim.literature_refs
            if bkey in self.literature
        ]

        return {
            "claim": claim.model_dump(),
            "experiments": linked_experiments,
            "literature": linked_literature,
            "is_fully_supported": (
                claim.evidence_status == EvidenceStatus.VERIFIED
                and (len(linked_experiments) > 0 or len(linked_literature) > 0)
            )
        }

    def summary(self) -> Dict[str, Any]:
        """
        Compute high-level audit summary metrics of the Claim-Evidence Graph,
        such as Unsupported Claim Rate.
        """
        total = len(self.claims)
        if total == 0:
            return {
                "total_claims": 0,
                "verified": 0,
                "drifted": 0,
                "unverified": 0,
                "refuted": 0,
                "unsupported_claim_rate": 0.0,
            }

        counts = {
            EvidenceStatus.VERIFIED: 0,
            EvidenceStatus.DRIFTED: 0,
            EvidenceStatus.UNVERIFIED: 0,
            EvidenceStatus.REFUTED: 0,
        }
        for claim in self.claims.values():
            status = claim.evidence_status
            counts[status] = counts.get(status, 0) + 1

        unsupported_count = len(self.get_unsupported_claims())
        return {
            "total_claims": total,
            "verified": counts[EvidenceStatus.VERIFIED],
            "drifted": counts[EvidenceStatus.DRIFTED],
            "unverified": counts[EvidenceStatus.UNVERIFIED],
            "refuted": counts[EvidenceStatus.REFUTED],
            "unsupported_claim_rate": round(unsupported_count / total, 4),
        }

    def to_json(self, filepath: Optional[Union[str, Path]] = None, indent: int = 2) -> str:
        """
        Serialize graph to JSON string, optionally writing to disk.

        Args:
            filepath: Optional destination path (e.g., 'evidence_graph.json').
            indent: JSON indentation formatting.

        Returns:
            Serialized JSON string.
        """
        json_str = self.model_dump_json(indent=indent)
        if filepath:
            p = Path(filepath)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json_str, encoding="utf-8")
        return json_str

    @classmethod
    def from_json(cls, json_str_or_path: Union[str, Path]) -> EvidenceGraph:
        """
        Deserialize an EvidenceGraph from a JSON string or file path.

        Args:
            json_str_or_path: JSON string or path to an existing JSON file.

        Returns:
            Instantiated EvidenceGraph.
        """
        if isinstance(json_str_or_path, Path):
            content = json_str_or_path.read_text(encoding="utf-8")
            return cls.model_validate_json(content)

        if isinstance(json_str_or_path, str):
            stripped = json_str_or_path.strip()
            # If it starts with JSON object notation, directly parse as JSON string
            if stripped.startswith("{"):
                return cls.model_validate_json(stripped)

            # Otherwise attempt to treat as a file path if valid
            try:
                p = Path(json_str_or_path)
                if p.is_file():
                    content = p.read_text(encoding="utf-8")
                    return cls.model_validate_json(content)
            except OSError:
                pass

            return cls.model_validate_json(json_str_or_path)

        raise ValueError(f"Unsupported input type for from_json: {type(json_str_or_path)}")

    @classmethod
    def from_file(cls, path: Union[str, Path]) -> EvidenceGraph:
        """
        Deserialize an EvidenceGraph directly from a file path.
        """
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(f"EvidenceGraph file not found: {path}")
        return cls.model_validate_json(p.read_text(encoding="utf-8"))
