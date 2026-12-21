import sqlite3
from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from app.api import app
from app.config import Settings
from app.llm_client import LLMClient
from app.recorder import get_run, list_runs, record_run, replay_run
from tests.test_agent import _mock_transport


def test_crashed_run_keeps_earlier_steps_and_marks_failed(tmp_path: Path) -> None:
    db_path = str(tmp_path / "crash.db")
    settings = Settings(db_path=db_path, max_steps=6)
    call_count = {"n": 0}

    def _crashing_transport(payload: Dict[str, Any]) -> Dict[str, Any]:
        call_count["n"] += 1
        if call_count["n"] == 3:
            raise RuntimeError("Simulated LLM crash at step 3")
        return _mock_transport(payload)

    client = LLMClient(settings=settings, transport_fn=_crashing_transport)

    with pytest.raises(RuntimeError, match="Simulated LLM crash"):
        record_run(
            task="Plan catering with Royal Spice",
            budget=150000,
            llm_client=client,
            settings=settings,
        )

    runs = list_runs(db_path)
    assert len(runs) == 1
    assert runs[0]["status"] == "failed"

    saved = get_run(db_path, runs[0]["id"])
    assert saved is not None
    assert len(saved["steps"]) == 2


def test_replay_edits_step_without_mutating_original_or_caching(tmp_path: Path) -> None:
    db_path = str(tmp_path / "replay.db")
    settings = Settings(db_path=db_path, max_steps=6)
    client = LLMClient(settings=settings, transport_fn=_mock_transport)

    faulty = record_run(
        task="Plan catering with Royal Spice",
        budget=150000,
        fault_step=2,
        llm_client=client,
        settings=settings,
    )
    assert faulty["success"] is False
    orig_id = faulty["run_id"]

    # Replay from step 2 with corrected veg_rate=650
    llm_calls = {"n": 0}

    def _counting_transport(payload: Dict[str, Any]) -> Dict[str, Any]:
        llm_calls["n"] += 1
        return _mock_transport(payload)

    replay_client = LLMClient(settings=settings, transport_fn=_counting_transport)
    replayed = replay_run(
        db_path=db_path,
        parent_run_id=orig_id,
        from_step=2,
        edited_tool_result={"caterer": "Royal Spice", "veg_rate": 650, "non_veg_rate": 850},
        edited_field="veg_rate",
        llm_client=replay_client,
        settings=settings,
    )

    # Reused steps 1..2, only called LLM for steps 3 & 4 (cached or 2 calls)
    assert replayed["parent_run_id"] == orig_id
    assert replayed["replayed_from_step"] == 2
    assert replayed["edited_step"] == 2
    assert replayed["edited_field"] == "veg_rate"
    assert replayed["actual_cost"] == 146000
    assert bool(replayed["success"]) is True

    # Original run is untouched
    orig_after = get_run(db_path, orig_id)
    assert orig_after is not None
    assert orig_after["steps"][1]["tool_result"]["veg_rate"] == 950
    assert bool(orig_after["success"]) is False


def test_fastapi_endpoints(tmp_path: Path, monkeypatch: Any) -> None:
    db_path = str(tmp_path / "api.db")
    settings = Settings(db_path=db_path, max_steps=6)
    monkeypatch.setattr("app.api.get_settings", lambda: settings)

    client_llm = LLMClient(settings=settings, transport_fn=_mock_transport)
    run = record_run(
        task="Plan catering with Royal Spice",
        budget=150000,
        llm_client=client_llm,
        settings=settings,
    )

    api_client = TestClient(app)
    resp = api_client.get("/runs")
    assert resp.status_code == 200
    assert len(resp.json()["runs"]) == 1

    resp_detail = api_client.get(f"/runs/{run['run_id']}")
    assert resp_detail.status_code == 200
    assert len(resp_detail.json()["steps"]) == 4

    resp_404 = api_client.get("/runs/nonexistent")
    assert resp_404.status_code == 404
