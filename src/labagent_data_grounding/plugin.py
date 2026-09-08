"""DataGroundingPlugin - injects real dataset metadata into code step prompts.

On `step/start` for the "code" step, reads the pilot dataset's schema
(columns, row count, sample rows) and appends it to the user prompt
so the LLM generates code that actually loads and uses real data
instead of fabricating synthetic simulations.

This is the "grounding" layer: the LLM sees concrete data structure
and produces domain-specific code (e.g., bike rebalancing) instead of
generic templates (e.g., M/M/c queue).
"""

from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Any, Optional

from labagent.plugin import Context

logger = logging.getLogger(__name__)


def _read_csv_schema(csv_path: Path, n_sample: int = 5) -> dict:
    """Read CSV header + first N rows + total row count."""
    if not csv_path.exists():
        return {"error": f"file not found: {csv_path}"}
    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if not header:
            return {"error": "empty CSV"}
        samples = []
        total = 0
        for i, row in enumerate(reader):
            total += 1
            if i < n_sample:
                samples.append(row)
    return {
        "columns": header,
        "n_rows": total + 1,  # +1 for header
        "sample_rows": samples,
        "file_path": str(csv_path),
    }


def _format_dataset_block(schema: dict) -> str:
    """Format dataset metadata as a prompt-injectable block."""
    if "error" in schema:
        return f"_[Dataset unavailable: {schema['error']}]_"
    cols = schema["columns"]
    n_rows = schema["n_rows"]
    samples = schema["sample_rows"]
    fp = schema["file_path"]
    lines = [
        "【可用真实数据集】",
        f"路径: {fp}",
        f"行数: {n_rows}",
        f"列: {', '.join(cols)}",
        "",
        "前几行样本:",
    ]
    # Header
    lines.append(" | ".join(cols))
    lines.append(" | ".join(["---"] * len(cols)))
    # Sample rows
    for row in samples:
        lines.append(" | ".join(str(c) for c in row))
    lines.append("")
    lines.append(
        "**要求**: 你的代码必须用 pandas 读取此 CSV,利用真实站点数据进行模拟/优化。"
        "不要用随机生成的合成数据,直接使用上述真实站点坐标、车辆数量和时间戳。"
    )
    return "\n".join(lines)


class DataGroundingPlugin:
    name = "data_grounding"
    inject = []

    def __init__(self, data_dir: Path | str = None, n_sample_rows: int = 5) -> None:
        self._data_dir = Path(data_dir) if data_dir else Path.cwd() / "pilot_data"
        self._n_sample = n_sample_rows
        self._ctx: Optional[Context] = None
        self._schema: dict | None = None

    def setup(self, ctx: Context) -> None:
        self._ctx = ctx
        # Pre-load dataset schema once
        csv_files = list(self._data_dir.glob("*.csv"))
        if csv_files:
            self._schema = _read_csv_schema(csv_files[0], self._n_sample)
            logger.info("data-grounding: loaded %s (%d rows, %d cols)",
                        csv_files[0].name,
                        self._schema.get("n_rows", 0),
                        len(self._schema.get("columns", [])))
        else:
            logger.warning("data-grounding: no CSV files found in %s", self._data_dir)
        ctx.on("step/start", lambda p: self._on_step_start(p))

    def _on_step_start(self, payload: dict[str, Any]) -> None:
        if payload.get("step") != "code":
            return
        if self._schema is None or "error" in self._schema:
            return
        dataset_block = _format_dataset_block(self._schema)
        if self._ctx is not None:
            self._ctx.emit("data_grounding/inject", {
                "step": "code",
                "dataset_block": dataset_block,
                "schema": self._schema,
            })

    def get_dataset_block(self) -> str:
        """Return the formatted dataset block for prompt injection."""
        if self._schema is None or "error" in self._schema:
            return ""
        return _format_dataset_block(self._schema)
