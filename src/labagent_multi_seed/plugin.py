"""MultiSeedPlugin - re-runs generated code N times with different random seeds.

Subscribes to `step/end` for the "code" step. When code runs successfully,
re-runs it n_seeds times with different random seeds injected at the top.
Emits `experiment/result` for each run (so DataAnalyzerPlugin accumulates).
After all seeds complete, emits `analysis/multi_seed` with aggregated stats.

This is the "statistical rigor" layer: reviewers demand N≥3 seeds with
mean±std and p-values, not just a single lucky run.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Optional

from labagent.plugin import Context

logger = logging.getLogger(__name__)

_CODE_BLOCK_RE = re.compile(r"```(?:python|py)?\n(.*?)```", re.DOTALL)

_SEED_INJECT_TEMPLATE = """\
import random as _random_seed_mod
import numpy as _np_seed_mod
_random_seed_mod.seed({seed})
_np_seed_mod.random.seed({seed})
try:
    import torch as _torch_seed_mod
    _torch_seed_mod.manual_seed({seed})
except ImportError:
    pass
"""


def _extract_code(text: str) -> Optional[str]:
    """Pull the first Python code block from text."""
    m = _CODE_BLOCK_RE.search(text or "")
    if m:
        return m.group(1)
    return None


def _inject_seed(code: str, seed: int) -> str:
    """Prepend seed initialization to the generated code."""
    inject = _SEED_INJECT_TEMPLATE.format(seed=seed)
    # Find the first import or code line and insert before it
    lines = code.split("\n")
    insert_idx = 0
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("import ") or stripped.startswith("from "):
            insert_idx = i
            break
    return "\n".join(lines[:insert_idx]) + inject + "\n" + "\n".join(lines[insert_idx:])


def _run_code_once(code: str, python_bin: str, timeout_s: int,
                   run_id: str, seed: int) -> dict[str, Any]:
    """Execute code in a subprocess, return stdout/stderr/rc."""
    t0 = time.time()
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".py", delete=False, prefix=f"seed_{seed}_"
    ) as f:
        f.write(code)
        script_path = f.name
    try:
        proc = subprocess.run(
            [python_bin, script_path],
            capture_output=True, text=True, timeout=timeout_s,
        )
        return {
            "stdout": proc.stdout or "",
            "stderr": proc.stderr or "",
            "returncode": proc.returncode,
            "duration_s": round(time.time() - t0, 4),
            "script_path": script_path,
            "seed": seed,
            "run_id": run_id,
        }
    except subprocess.TimeoutExpired as e:
        return {
            "stdout": e.stdout.decode("utf-8", "replace") if e.stdout else "",
            "stderr": f"timeout after {timeout_s}s",
            "returncode": -1,
            "duration_s": round(time.time() - t0, 4),
            "script_path": script_path,
            "seed": seed,
            "run_id": run_id,
        }
    except Exception as e:
        return {
            "stdout": "",
            "stderr": f"runner error: {e}",
            "returncode": -1,
            "duration_s": round(time.time() - t0, 4),
            "script_path": script_path,
            "seed": seed,
            "run_id": run_id,
        }


class MultiSeedPlugin:
    name = "multi_seed"
    inject = []

    def __init__(self, n_seeds: int = 3, seeds: list[int] | None = None,
                 timeout_s: int = 60, python_bin: str | None = None) -> None:
        self._n_seeds = n_seeds
        self._seeds = seeds or [42 + i * 7 for i in range(n_seeds)]
        self._timeout_s = timeout_s
        self._python = python_bin or sys.executable
        self._ctx: Optional[Context] = None

    def setup(self, ctx: Context) -> None:
        self._ctx = ctx
        ctx.on("step/end", lambda p: self._on_step_end(p))
        logger.info("multi-seed plugin: ready (n_seeds=%d, seeds=%s)",
                     self._n_seeds, self._seeds[:self._n_seeds])

    def _on_step_end(self, payload: dict[str, Any]) -> None:
        if payload.get("step") != "code":
            return
        result = payload.get("result") or {}
        # Only re-run if the original code succeeded (rc=0)
        if result.get("returncode", -1) != 0:
            return
        # Extract code from the step output
        text = (result.get("output") or "") + "\n" + (
            (result.get("processed") or {}).get("code") or ""
        )
        code = _extract_code(text)
        if not code:
            return
        self.run_baseline({"run_id": payload.get("run_id", "run"), "code": code})

    def run_baseline(self, payload: dict[str, Any]) -> None:
        """Run N seeded repetitions of a successful baseline experiment."""
        code = payload.get("code") or ""
        if not code:
            return
        run_id = payload.get("run_id", "run")
        logger.info("multi-seed: re-running code %d times with seeds %s",
                     self._n_seeds, self._seeds[:self._n_seeds])
        all_results = []
        for i, seed in enumerate(self._seeds[:self._n_seeds]):
            seeded_code = _inject_seed(code, seed)
            ev = _run_code_once(seeded_code, self._python, self._timeout_s,
                                run_id, seed)
            ev["step"] = "code"
            ev["seed_index"] = i
            ev["seed"] = seed
            ev["is_seed"] = True
            if self._ctx is not None:
                self._ctx.emit("experiment/result", ev)
            all_results.append(ev)
            logger.info("multi-seed: seed=%d rc=%d stdout_preview=%s",
                        seed, ev["returncode"],
                        (ev.get("stdout") or "")[:100])
        # Emit aggregation event
        successful = [r for r in all_results if r["returncode"] == 0]
        ev_agg = {
            "run_id": run_id,
            "n_seeds": self._n_seeds,
            "n_successful": len(successful),
            "seeds": [r["seed"] for r in all_results],
            "results": all_results,
        }
        if self._ctx is not None:
            self._ctx.emit("analysis/multi_seed", ev_agg)
