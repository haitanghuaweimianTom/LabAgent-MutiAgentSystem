"""RuntimeSession: checkpoints, resume, budget control and run reports."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .models import BudgetConfig, RunManifest, StepRecord
from .store import (ArtifactLedger, append_jsonl, atomic_write_json,
                    read_jsonl, sha256_bytes, sha256_file)

RUNTIME_DIR = "runtime"


def detect_git_sha(root: Path) -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(root),
            stderr=subprocess.DEVNULL, timeout=3,
        ).decode().strip()
    except Exception:
        return ""


class BudgetExceeded(RuntimeError):
    """Raised when a hard operational limit is hit."""


class RuntimeSession:
    """Durable per-run controller attached to an output directory."""

    def __init__(self, root: Path, manifest: RunManifest | None = None):
        self.root = Path(root)
        self.dir = self.root / RUNTIME_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.dir / "manifest.json"
        self.checkpoint_path = self.dir / "checkpoint.json"
        self.trace_path = self.dir / "trace.jsonl"
        self.report_json_path = self.dir / "run_report.json"
        self.report_md_path = self.root / "run_report.md"
        self.ledger = ArtifactLedger(self.root)
        self.manifest = manifest or self.load_manifest()
        self.steps: dict[str, StepRecord] = self._load_checkpoint()
        self._run_start = time.time()

    # ----- manifest -----

    @classmethod
    def create(cls, root: Path, *, run_id: str, problem: str, profile: Path,
               provider: str, steps: list[str], budget: BudgetConfig | None = None,
               metadata: dict[str, Any] | None = None, repo_root: Path | None = None) -> "RuntimeSession":
        repo_root = Path(repo_root or Path(__file__).resolve().parents[2])
        manifest = RunManifest(
            run_id=run_id,
            problem=problem,
            problem_sha256=sha256_bytes(problem.encode("utf-8")),
            profile=Path(profile).stem,
            profile_sha256=sha256_file(profile),
            provider=provider,
            steps=list(steps),
            git_sha=detect_git_sha(repo_root),
            python_version=sys.version.split()[0],
            created_at=time.time(),
            status="created",
            budget=budget or BudgetConfig(),
            metadata=metadata or {},
        )
        sess = cls(root, manifest)
        sess.save_manifest()
        if not sess.checkpoint_path.exists():
            sess._init_checkpoint()
        sess.trace("session/created", {"run_id": run_id, "steps": steps})
        return sess

    def load_manifest(self) -> RunManifest:
        if not self.manifest_path.exists():
            raise FileNotFoundError(f"No manifest at {self.manifest_path}; run with `run` first")
        return RunManifest.from_dict(
            __import__("json").loads(self.manifest_path.read_text(encoding="utf-8"))
        )

    def save_manifest(self) -> None:
        atomic_write_json(self.manifest_path, self.manifest.to_dict())

    def _init_checkpoint(self) -> None:
        self.steps = {s: StepRecord(step=s, status="pending") for s in self.manifest.steps}
        self._save_checkpoint()

    def _load_checkpoint(self) -> dict[str, StepRecord]:
        if not self.checkpoint_path.exists():
            return {s: StepRecord(step=s, status="pending") for s in self.manifest.steps}
        data = __import__("json").loads(self.checkpoint_path.read_text(encoding="utf-8"))
        out = {s: StepRecord(step=s, status="pending") for s in self.manifest.steps}
        for name, rec in (data.get("steps") or {}).items():
            if name in out:
                out[name] = StepRecord.from_dict(rec)
        return out

    def _save_checkpoint(self) -> None:
        atomic_write_json(self.checkpoint_path, {
            "run_id": self.manifest.run_id,
            "updated_at": time.time(),
            "steps": {k: v.to_dict() for k, v in self.steps.items()},
        })

    def trace(self, kind: str, payload: dict[str, Any]) -> None:
        append_jsonl(self.trace_path, {
            "ts": time.time(), "kind": kind, "run_id": self.manifest.run_id,
            "payload": payload,
        })

    # ----- resume / budget -----

    def completed_steps(self) -> list[str]:
        return [s for s in self.manifest.steps
                if s in self.steps and self.steps[s].status == "succeeded"]

    def resume_context(self) -> tuple[dict[str, dict], dict[str, str], int]:
        """Return (results, prior_outputs, total_tokens) reconstructed from checkpoints."""
        results: dict[str, dict] = {}
        prior_outputs: dict[str, str] = {}
        total_tokens = 0
        for name in self.completed_steps():
            rec = self.steps[name]
            output_file = self.dir / "outputs" / f"{name}.txt"
            text = output_file.read_text(encoding="utf-8") if output_file.exists() else ""
            results[name] = {
                "step": name, "output": text, "tokens": rec.tokens,
                "duration_s": rec.duration_s, "resumed": True,
            }
            prior_outputs[name] = text
            total_tokens += rec.tokens
        return results, prior_outputs, total_tokens

    def check_budget(self, *, step: str, extra_tokens: int = 0) -> None:
        b = self.manifest.budget
        elapsed = time.time() - self._run_start
        used_tokens = sum(r.tokens for r in self.steps.values()) + extra_tokens
        if elapsed > b.max_wall_seconds:
            raise BudgetExceeded(f"wall time {elapsed:.1f}s > {b.max_wall_seconds}s")
        if used_tokens > b.max_total_tokens:
            raise BudgetExceeded(f"tokens {used_tokens} > {b.max_total_tokens}")
        if b.max_cost_usd is not None:
            est = used_tokens * 0.000_01  # conservative default rate; override via metadata
            if est > b.max_cost_usd:
                raise BudgetExceeded(f"estimated cost ${est:.3f} > ${b.max_cost_usd}")

    def mark_step_running(self, step: str) -> float:
        rec = self.steps.get(step, StepRecord(step=step, status="pending"))
        rec.status = "running"
        rec.attempt += 1
        rec.started_at = time.time()
        rec.error = ""
        self.steps[step] = rec
        self._save_checkpoint()
        self.trace("step/start", {"step": step, "attempt": rec.attempt})
        return rec.started_at

    def mark_step_done(self, step: str, *, result: dict[str, Any], started_at: float,
                       output_text: str = "", tokens: int = 0, status: str = "succeeded",
                       error: str = "") -> StepRecord:
        rec = self.steps.get(step, StepRecord(step=step, status="pending"))
        rec.status = status
        rec.duration_s = round(time.time() - started_at, 4)
        rec.finished_at = time.time()
        rec.tokens = int(tokens or result.get("tokens", 0) or 0)
        rec.error = error or str(result.get("error", ""))
        text = output_text or str(result.get("output", ""))
        if text:
            out_dir = self.dir / "outputs"
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / f"{step}.txt").write_text(text, encoding="utf-8")
            rec.output_sha256 = sha256_bytes(text.encode("utf-8"))
        rec.output_preview = text[:240]
        self.steps[step] = rec
        self._save_checkpoint()
        if text:
            self.ledger.register(f"runtime/outputs/{step}.txt", kind="step_output", step=step)
        self.trace("step/end", {"step": step, "status": status, "tokens": rec.tokens,
                                "duration_s": rec.duration_s, "error": rec.error})
        return rec

    def finalize(self, *, status: str = "completed", extra_files: list[str] | None = None,
                 audit: dict[str, Any] | None = None,
                 pipeline: dict[str, Any] | None = None) -> dict[str, Any]:
        self.manifest.status = status
        self.save_manifest()
        if extra_files:
            for rel in extra_files:
                p = self.root / rel
                if p.exists():
                    try:
                        self.ledger.register(rel, kind="pipeline_output")
                    except FileNotFoundError:
                        pass
        report = self.build_report(audit=audit, pipeline=pipeline)
        atomic_write_json(self.report_json_path, report)
        self.report_md_path.write_text(render_report_md(report), encoding="utf-8")
        self.ledger.register("runtime/run_report.json", kind="report")
        self.ledger.register("run_report.md", kind="report")
        self.trace("session/end", {"status": status, "steps": len(self.steps)})
        return report

    def build_report(self, *, audit: dict[str, Any] | None = None,
                     pipeline: dict[str, Any] | None = None) -> dict[str, Any]:
        ver = self.ledger.verify()
        step_rows = [r.to_dict() for r in self.steps.values()]
        return {
            "run_id": self.manifest.run_id,
            "status": self.manifest.status,
            "provider": self.manifest.provider,
            "profile": self.manifest.profile,
            "git_sha": self.manifest.git_sha,
            "problem_sha256": self.manifest.problem_sha256,
            "profile_sha256": self.manifest.profile_sha256,
            "budget": self.manifest.budget.to_dict(),
            "steps": step_rows,
            "totals": {
                "steps": len(step_rows),
                "succeeded": sum(1 for r in step_rows if r["status"] == "succeeded"),
                "failed": sum(1 for r in step_rows if r["status"] in ("failed", "budget_exceeded")),
                "tokens": sum(r["tokens"] for r in step_rows),
                "duration_s": round(sum(r["duration_s"] for r in step_rows), 3),
            },
            "artifact_integrity": ver,
            "pipeline": pipeline or {},
            "evidence_audit": audit or {},
            "generated_at": time.time(),
        }

    @classmethod
    def doctor(cls, repo_root: Path) -> dict[str, Any]:
        """Environment preflight check with actionable diagnostics."""
        checks: list[dict[str, Any]] = []

        def add(name: str, ok: bool, detail: str) -> None:
            checks.append({"check": name, "ok": ok, "detail": detail})

        add("python", sys.version_info >= (3, 11), sys.version.split()[0])
        for mod in ("yaml", "httpx", "numpy", "scipy", "pulp", "pint", "pytest"):
            try:
                __import__(mod)
                add(f"dep:{mod}", True, "installed")
            except ImportError:
                add(f"dep:{mod}", False, "missing; pip install -r requirements.txt")
        keys = [k for k in ("MINIMAX_API_KEY", "SPARK_API_KEY", "API_KEY") if os.environ.get(k)]
        add("llm_credentials", bool(keys),
            ",".join(keys) if keys else "none; offline mock mode available (--provider mock)")
        try:
            import shutil
            xelatex = bool(shutil.which("xelatex"))
            add("xelatex", xelatex, "available" if xelatex else "missing; PDF compilation disabled")
        except Exception as e:
            add("xelatex", False, str(e))
        add("git_repo", (Path(repo_root) / ".git").exists(), detect_git_sha(repo_root) or "not a git repo")
        return {
            "ready": all(c["ok"] for c in checks
                         if c["check"] not in ("llm_credentials", "xelatex")),
            "checks": checks,
        }


def render_report_md(report: dict[str, Any]) -> str:
    t = report["totals"]
    v = report["artifact_integrity"]
    pipe = report.get("pipeline") or {}
    lines = [
        f"# LabAgent Run Report — `{report['run_id']}`",
        "",
        f"- Status: **{report['status']}**",
        f"- Profile: `{report['profile']}` · Provider: `{report['provider']}`",
        f"- Git SHA: `{report['git_sha'] or 'n/a'}`",
        f"- Stages: {t['succeeded']}/{t['steps']} succeeded, {t['failed']} failed",
        f"- Tokens: {t['tokens']} · Stage time: {t['duration_s']}s",
        "",
        "## Pipeline Outcomes",
        "",
        "| Item | Value |",
        "| --- | --- |",
        f"| Experiments executed | {pipe.get('experiments', 0)} |",
        f"| Successful experiments | {pipe.get('experiments_ok', 0)} |",
        f"| Code self-heal retries | {pipe.get('code_retries', 0)} |",
        f"| Multi-seed runs | {pipe.get('multi_seed_runs', 0)} |",
        f"| Ablations executed | {pipe.get('ablations', 0)} |",
        f"| Self-review rounds | {pipe.get('review_rounds', 0)} |",
        f"| Final review | {pipe.get('final_recommendation', 'n/a')} |",
        f"| Paper | `{pipe.get('paper_path', 'paper.md')}` |",
        f"| LaTeX | `{pipe.get('latex_path', 'n/a')}` |",
        "",
        "## Stage Timeline",
        "",
        "| Stage | Status | Attempts | Tokens | Duration (s) |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for s in report["steps"]:
        lines.append(f"| {s['step']} | {s['status']} | {s['attempt']} | {s['tokens']} | "
                     f"{s['duration_s']} |")
    audit = report.get("evidence_audit") or {}
    if audit:
        lines += ["", "## Evidence Audit", "", "```json",
                  __import__("json").dumps(audit, ensure_ascii=False, indent=2)[:2000], "```"]
    if not v["passed"]:
        lines += ["", "## Artifact Notes", "",
                  f"- {v['verified']}/{v['total']} artifacts matched recorded hashes; "
                  f"missing: {len(v['missing'])}, changed: {len(v['tampered'])}"]
    lines.append("")
    return "\n".join(lines)
