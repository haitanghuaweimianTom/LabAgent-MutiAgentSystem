"""Tests for labagent_data_grounding plugin."""
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from labagent.plugin import Context


def _make_csv(tmp_path, rows=3):
    """Create a small CSV for testing."""
    csv_path = tmp_path / "test_data.csv"
    with open(csv_path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["station_id", "name", "bikes", "docks"])
        for i in range(rows):
            writer.writerow([i, f"Station {i}", i * 2, 10 - i])
    return csv_path


def test_read_csv_schema(tmp_path):
    from labagent_data_grounding.plugin import _read_csv_schema
    csv_path = _make_csv(tmp_path, rows=5)
    schema = _read_csv_schema(csv_path, n_sample=3)
    assert schema["columns"] == ["station_id", "name", "bikes", "docks"]
    assert schema["n_rows"] == 6  # 5 data rows + 1 header
    assert len(schema["sample_rows"]) == 3
    assert schema["sample_rows"][0] == ["0", "Station 0", "0", "10"]


def test_read_csv_schema_missing():
    from labagent_data_grounding.plugin import _read_csv_schema
    schema = _read_csv_schema(Path("/nonexistent/file.csv"))
    assert "error" in schema


def test_format_dataset_block(tmp_path):
    from labagent_data_grounding.plugin import _read_csv_schema, _format_dataset_block
    csv_path = _make_csv(tmp_path, rows=10)
    schema = _read_csv_schema(csv_path, n_sample=3)
    block = _format_dataset_block(schema)
    assert "station_id" in block
    assert "Station 0" in block
    assert "10" in block  # n_rows
    assert "pandas" in block.lower() or "读取" in block


def test_format_dataset_block_error():
    from labagent_data_grounding.plugin import _format_dataset_block
    block = _format_dataset_block({"error": "file not found"})
    assert "unavailable" in block.lower() or "not found" in block.lower()


def test_data_grounding_plugin_emits(tmp_path):
    from labagent_data_grounding.plugin import DataGroundingPlugin
    csv_path = _make_csv(tmp_path, rows=10)
    captured = []
    ctx = Context()
    p = DataGroundingPlugin(data_dir=tmp_path)
    p.setup(ctx)
    ctx.on("data_grounding/inject", lambda r: captured.append(r))
    # Emit step/start for code step
    ctx.emit("step/start", {"step": "code", "run_id": "test"})
    assert len(captured) == 1
    assert "station_id" in captured[0]["dataset_block"]
    assert captured[0]["schema"]["n_rows"] == 11  # 10 data + 1 header


def test_data_grounding_plugin_ignores_non_code(tmp_path):
    from labagent_data_grounding.plugin import DataGroundingPlugin
    csv_path = _make_csv(tmp_path)
    captured = []
    ctx = Context()
    p = DataGroundingPlugin(data_dir=tmp_path)
    p.setup(ctx)
    ctx.on("data_grounding/inject", lambda r: captured.append(r))
    ctx.emit("step/start", {"step": "writing", "run_id": "test"})
    assert len(captured) == 0
