"""Unit and Integration Tests for LabAgent 2.0 Backend API Router."""

import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))
sys.path.insert(0, str(PROJECT_ROOT))

from app.main import app

client = TestClient(app)


def test_api_paper_generation_validation_error():
    """Verify that empty problem_text fails with HTTP 400."""
    res = client.post("/api/v1/labagent/paper/generate", json={"problem_text": "   "})
    assert res.status_code == 400
    assert "描述不能为空" in res.json().get("detail", "")


def test_api_paper_generation_and_full_lifecycle():
    """Verify end-to-end paper generation via API, status tracking, results, and artifact download."""
    payload = {
        "problem_text": "城市共享单车早晚高峰供需失衡的动态调度优化数学模型，具有容量与时空守恒约束。",
        "track": "mcm",
        "domain": "operations_research",
        "provider": "mock",
        "project_name": "API_Test_Project",
        "author_name": "Test Team #999",
        "target_venue": "MCM 2026",
    }

    # 1. Start generation
    start_res = client.post("/api/v1/labagent/paper/generate", json=payload)
    assert start_res.status_code == 200
    data = start_res.json()
    assert "task_id" in data
    task_id = data["task_id"]

    # 2. Wait for background execution to complete
    for _ in range(30):
        status_res = client.get(f"/api/v1/labagent/paper/status/{task_id}")
        assert status_res.status_code == 200
        st = status_res.json()
        if st["status"] == "completed":
            break
        elif st["status"] == "failed":
            pytest.fail(f"Pipeline failed: {st.get('error')}")
        time.sleep(0.3)

    assert st["status"] == "completed"
    assert st["progress"] == 100.0

    # 3. Retrieve completed result payload
    result_res = client.get(f"/api/v1/labagent/paper/result/{task_id}")
    assert result_res.status_code == 200
    res_data = result_res.json()
    assert res_data["success"] is True
    assert "paper_md" in res_data
    assert len(res_data["paper_md"]) > 100
    assert "download_urls" in res_data

    # 4. Check style audit: 0 overclaims, 0 defensive hedges, 0 AI tropes, 0 placeholders
    style = res_data["style_audit"]
    assert len(style["overclaims"]) == 0
    assert len(style["defensive_writing"]) == 0
    assert len(style["ai_cliches"]) == 0
    assert len(style["placeholders_and_ai_leaks"]) == 0

    # 5. Check artifact downloads
    urls = res_data["download_urls"]
    dl_pdf = client.get(urls["pdf"])
    assert dl_pdf.status_code == 200
    assert len(dl_pdf.content) > 100

    dl_md = client.get(urls["markdown"])
    assert dl_md.status_code == 200
    assert "MCM" in dl_md.text

    # 6. Check history listing
    hist_res = client.get("/api/v1/labagent/paper/history")
    assert hist_res.status_code == 200
    tasks = hist_res.json()
    assert any(t["task_id"] == task_id for t in tasks)
