"""AblationExecutorPlugin - generates and runs ablated code variants.

Listens to `ablation/proposals`. For each proposal, asks the LLM to
generate a modified version of the original code that removes/replaces
one component. Then runs each ablated variant and emits experiment/result
events so DataAnalyzerPlugin can compare original vs ablated.

This closes the "no ablation evidence" gap: reviewers see a comparison
table showing what happens when each component is removed.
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

ABLATION_SYSTEM = (
    "你是 Python 工程师。给定一段原始代码和一个 ablation 修改描述,"
    "请生成修改后的代码。要求:\n"
    "1. 用 ```python 开头,``` 结尾包裹代码\n"
    "2. 根据 ablation 描述,删除/替换/禁用对应组件\n"
    "3. 保持代码其余部分不变\n"
    "4. 代码末尾用 print 输出 `metric_name: value` 格式的关键指标\n"
    "5. 必须包含 `if __name__ == \"__main__\":` 块\n"
    "6. 代码必须可直接运行"
)


def _extract_code(text: str) -> Optional[str]:
    m = _CODE_BLOCK_RE.search(text or "")
    return m.group(1) if m else None


def _run_code(code: str, python_bin: str, timeout_s: int,
              run_id: str, ablation_name: str) -> dict[str, Any]:
    t0 = time.time()
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".py", delete=False, prefix=f"ablation_{ablation_name}_"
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
            "run_id": run_id,
        }
    except subprocess.TimeoutExpired as e:
        return {
            "stdout": e.stdout.decode("utf-8", "replace") if e.stdout else "",
            "stderr": f"timeout after {timeout_s}s",
            "returncode": -1,
            "duration_s": round(time.time() - t0, 4),
            "script_path": script_path,
            "run_id": run_id,
        }
    except Exception as e:
        return {
            "stdout": "",
            "stderr": f"runner error: {e}",
            "returncode": -1,
            "duration_s": round(time.time() - t0, 4),
            "script_path": script_path,
            "run_id": run_id,
        }


class AblationExecutorPlugin:
    name = "ablation_executor"
    inject = ["llm_call"]

    def __init__(self, llm_call: Callable = None, timeout_s: int = 60,
                 python_bin: str | None = None, out_dir: Path | str = None) -> None:
        self._llm = llm_call
        self._timeout_s = timeout_s
        self._python = python_bin or sys.executable
        self._out_dir = Path(out_dir) if out_dir else (Path.cwd() / ".ablations")
        self._ctx: Optional[Context] = None

    def setup(self, ctx: Context) -> None:
        if self._llm is None:
            self._llm = ctx.require("llm_call")
        self._ctx = ctx
        self._out_dir.mkdir(parents=True, exist_ok=True)
        ctx.on("ablation/proposals", lambda p: self._on_proposals(p))
        logger.info("ablation-executor: ready")

    def _on_proposals(self, payload: dict[str, Any]) -> None:
        run_id = payload.get("run_id", "run")
        proposals = payload.get("proposals") or []
        baseline_output = payload.get("baseline_output") or ""
        # We need the original code — look for it in the stage_results
        # The original code is in the code step output
        raw_code = (payload.get("code") or "").strip()
        if raw_code and "```" not in raw_code:
            original_code = raw_code
        else:
            original_code = self._extract_original_code(raw_code or baseline_output)
        if not original_code:
            logger.warning("ablation-executor: no original code found")
            return
        for proposal in proposals:
            name = proposal.get("name", "ablation")
            modification = proposal.get("modification", "")
            logger.info("ablation-executor: running ablation '%s': %s", name, modification)
            # Generate ablated code
            ablated_code = self._generate_ablated_code(
                original_code, name, modification)
            if not ablated_code:
                logger.warning("ablation-executor: failed to generate code for '%s'", name)
                continue
            # Run ablated code
            ev = _run_code(ablated_code, self._python, self._timeout_s,
                           f"{run_id}-ablation-{name}", name)
            ev["step"] = "code"
            ev["ablation_name"] = name
            ev["ablation_modification"] = modification
            ev["is_ablation"] = True
            # Persist
            (self._out_dir / f"{run_id}-{name}.json").write_text(
                json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8",
            )
            if self._ctx is not None:
                self._ctx.emit("experiment/result", ev)
            logger.info("ablation-executor: '%s' rc=%d", name, ev["returncode"])

    def _extract_original_code(self, text: str) -> Optional[str]:
        """Try to find the original code from the baseline output or step results."""
        # Look for code block in the output
        m = _CODE_BLOCK_RE.search(text)
        if m:
            return m.group(1)
        return None

    def _generate_ablated_code(self, original_code: str, name: str,
                               modification: str) -> Optional[str]:
        """Ask LLM to generate ablated version of the code."""
        user = (
            f"【原始代码】\n```python\n{original_code}\n```\n\n"
            f"【Ablation: {name}】\n{modification}\n\n"
            "请生成修改后的代码(用 ```python``` 包裹,代码末尾 print 关键指标)。"
        )
        try:
            resp = self._llm(ABLATION_SYSTEM, user, max_tokens=8000)
            content = resp.get("choices", [{}])[0].get("message", {}).get("content", "")
            return _extract_code(content)
        except Exception as e:
            logger.warning("ablation-executor: LLM generation failed: %s", e)
            return None
