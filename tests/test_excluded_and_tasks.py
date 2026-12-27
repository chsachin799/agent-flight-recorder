from pathlib import Path

import pytest

from app.db import get_connection, init_db
from app.recorder import exclude_runs, list_runs
from app.tasks import TASK_SUITE, compute_task_expected
from app.tools import execute_tool, get_caterer_rate
from run_batch import count_completed_runs


def test_all_veg_tasks_explicit_rule_and_expected_costs() -> None:
    expected_by_id = {
        20: 130000,
        21: 110000,
        22: 100000,
        23: 136500,
    }
    tasks_by_id = {t["id"]: t for t in TASK_SUITE}
    for tid, expected_cost in expected_by_id.items():
        spec = tasks_by_id[tid]
        assert "Ignore the guest list's veg and non-veg split." in spec["task"]
        assert "All 200 guests eat the veg menu." in spec["task"]
        res = compute_task_expected(spec)
        assert res["cannot_be_done"] is False
        assert res["expected_cost"] == expected_cost


def test_exclude_runs_hides_from_eval_and_resume_without_deleting(tmp_path: Path) -> None:
    db_path = str(tmp_path / "test.db")
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT INTO runs (id, task, budget, status, success) VALUES (?, ?, ?, ?, ?)",
            ("r1", "task A", 1000, "completed", 0),
        )
        conn.execute(
            "INSERT INTO runs (id, task, budget, status, success) VALUES (?, ?, ?, ?, ?)",
            ("r2", "task A", 1000, "completed", 1),
        )
        conn.commit()
    finally:
        conn.close()

    updated = exclude_runs(db_path, ["r1"], "Ambiguous task")
    assert updated == 1

    all_runs = list_runs(db_path, include_excluded=True)
    assert len(all_runs) == 2
    r1 = next(r for r in all_runs if r["id"] == "r1")
    assert r1["excluded"] == 1
    assert r1["excluded_reason"] == "Ambiguous task"

    eval_runs = list_runs(db_path, include_excluded=False)
    assert [r["id"] for r in eval_runs] == ["r2"]

    assert count_completed_runs(db_path, "task A", 1000, None) == 1


def test_unknown_caterer_returns_error_dict_while_other_errors_raise(tmp_path: Path) -> None:
    db_path = str(tmp_path / "test.db")
    res = get_caterer_rate("Golden Lotus")
    assert "error" in res
    assert "Golden Lotus" in res["error"]

    exec_res = execute_tool("get_caterer_rate", {"caterer_name": "Taj Banquet"}, db_path)
    assert "error" in exec_res
    assert "Taj Banquet" in exec_res["error"]

    with pytest.raises(ValueError):
        execute_tool("nonexistent_tool", {}, db_path)


def test_fault_injection_on_error_result_does_not_crash(tmp_path: Path) -> None:
    db_path = str(tmp_path / "test.db")
    res = execute_tool(
        "get_caterer_rate",
        {"caterer_name": "Golden Lotus"},
        db_path,
        inject_fault=True,
        fault_type="wrong_veg_rate",
    )
    assert res == {"error": "Unknown caterer: Golden Lotus"}


def test_choose_fault_for_task_and_skipped_faults(tmp_path: Path) -> None:
    from run_batch import choose_fault_for_task, is_fault_skipped, record_skipped_fault

    assert choose_fault_for_task({"id": 26, "cannot_be_done": True}) is None
    for tid in (20, 21, 22, 23):
        cfg = choose_fault_for_task({"id": tid, "all_veg": True})
        assert cfg is not None
        assert cfg[1] != "wrong_non_veg_rate"

    db_path = str(tmp_path / "test.db")
    init_db(db_path)
    assert is_fault_skipped(db_path, 20, 1, "wrong_veg_count") is False
    record_skipped_fault(db_path, 20, 1, "wrong_veg_count", "never fired")
    assert is_fault_skipped(db_path, 20, 1, "wrong_veg_count") is True


def test_fault_had_no_effect_excluded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import run_batch

    db_path = str(tmp_path / "test.db")
    init_db(db_path)
    conn = get_connection(db_path)
    conn.execute(
        "INSERT INTO runs (id, task, budget, status) VALUES (?, ?, ?, ?)",
        ("r_no_effect", "task 23", 140000, "completed"),
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(
        run_batch,
        "record_run",
        lambda **kwargs: {
            "run_id": "r_no_effect",
            "actual_cost": 136500,
            "actual_within_budget": True,
            "actual_cannot_be_done": False,
            "steps": [{"step_index": 2, "injected_fault": True}],
        },
    )
    monkeypatch.setattr(
        run_batch,
        "compute_task_expected",
        lambda spec: {"expected_cost": 136500, "cannot_be_done": False},
    )

    spec = {"id": 23, "task": "task 23", "budget": 140000, "caterer": "Royal Spice"}
    run_batch.run_one_trial(spec, fault_step=2, fault_type="wrong_veg_rate", db_path=db_path)

    rows = list_runs(db_path, include_excluded=True)
    assert len(rows) == 1
    assert rows[0]["success"] == 1
    assert rows[0]["excluded"] == 1
    assert rows[0]["excluded_reason"] == "fault had no effect"
    assert list_runs(db_path, include_excluded=False) == []


def test_harder_tasks_31_to_40_expected_costs() -> None:
    expected_by_id = {
        31: 162540,
        32: 177520,
        33: 110200,
        34: 143100,
        35: 132600,
        36: 126840,
        37: 153431,
        38: 118642,
        39: 172280,
        40: 127339,
    }
    tasks_by_id = {t["id"]: t for t in TASK_SUITE}
    for tid, expected_cost in expected_by_id.items():
        res = compute_task_expected(tasks_by_id[tid])
        assert res["cannot_be_done"] is False
        assert res["expected_cost"] == expected_cost


def test_cleaned_dataset_invariants() -> None:
    db_path = "flight_recorder.db"
    rows = list_runs(db_path, include_excluded=False)
    suite_tasks = {t["task"] for t in TASK_SUITE}
    cannot_be_done_tasks = {t["task"] for t in TASK_SUITE if t["id"] in (26, 27, 28, 29, 30)}

    for r in rows:
        assert r["task"] in suite_tasks, f"Non-benchmark task not excluded: {r['id']}"
        if r["fault_step"] is not None:
            assert r["task"] not in cannot_be_done_tasks, f"Fault run on cannot_be_done task not excluded: {r['id']}"
            assert r["success"] != 1, f"Fault run with success=1 not excluded: {r['id']}"

    all_rows = list_runs(db_path, include_excluded=True)
    for r in all_rows:
        if r["excluded"]:
            assert r["excluded_reason"], f"Excluded run missing reason: {r['id']}"


def test_run_batch_cli_tasks_and_mode_filters(tmp_path, monkeypatch) -> None:
    import sys
    import run_batch
    from types import SimpleNamespace

    assert run_batch.parse_task_ids("31-33,35") == {31, 32, 33, 35}

    db_path = str(tmp_path / "batch_test.db")
    init_db(db_path)
    monkeypatch.setattr(run_batch, "get_settings", lambda: SimpleNamespace(db_path=db_path))

    calls = []

    def fake_run_one_trial(spec, fault_step, fault_type, db_path):
        calls.append((spec["id"], fault_step))
        return "r_fake"

    monkeypatch.setattr(run_batch, "run_one_trial", fake_run_one_trial)
    monkeypatch.setattr(run_batch.time, "sleep", lambda _: None)

    # --tasks 31-32 --natural-only --natural-repeats 2
    monkeypatch.setattr(sys, "argv", ["run_batch.py", "--tasks", "31-32", "--natural-only", "--natural-repeats", "2", "--delay", "0"])
    run_batch.main()
    assert calls == [(31, None), (31, None), (32, None), (32, None)]

    # --tasks 31-32 --fault-only
    calls.clear()
    monkeypatch.setattr(sys, "argv", ["run_batch.py", "--tasks", "31-32", "--fault-only", "--delay", "0"])
    run_batch.main()
    assert len(calls) == 2
    assert all(tid in (31, 32) and fs is not None for tid, fs in calls)


def test_label_failures_ui_has_no_failure_source_dropdown_and_db_consistent() -> None:
    import pathlib
    import sqlite3

    ui_src = pathlib.Path("ui/streamlit_app.py").read_text(encoding="utf-8")
    assert '"Failure Source"' not in ui_src

    conn = sqlite3.connect("flight_recorder.db")
    mismatches = conn.execute(
        """
        SELECT fl.run_id, fl.failure_source, r.fault_step
        FROM failure_labels fl
        JOIN runs r ON r.id = fl.run_id
        WHERE fl.failure_source != CASE WHEN r.fault_step IS NOT NULL THEN 'injected' ELSE 'natural' END
        """
    ).fetchall()
    conn.close()
    assert mismatches == []


def test_sample_db_has_4_runs_no_cache_and_no_api_keys() -> None:
    import pathlib
    import sqlite3

    sample_path = pathlib.Path("data/sample_flight_recorder.db")
    assert sample_path.exists()
    raw = sample_path.read_bytes()
    for pat in (b"gsk_", b"AIza", b"LLM_API_KEY"):
        assert pat not in raw

    conn = sqlite3.connect(str(sample_path))
    assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 5
    assert conn.execute("SELECT COUNT(*) FROM response_cache").fetchone()[0] == 0
    conn.close()


def test_sample_db_replayed_runs_have_visible_parents() -> None:
    visible = list_runs("data/sample_flight_recorder.db", include_excluded=False)
    visible_ids = {r["id"] for r in visible}
    for r in visible:
        if r["parent_run_id"] is not None:
            assert r["parent_run_id"] in visible_ids, f"Missing/excluded parent {r['parent_run_id']} for replay {r['id']}"


def test_streamlit_app_smoke_with_sample_db(monkeypatch) -> None:
    from types import SimpleNamespace
    from streamlit.testing.v1 import AppTest
    import app.config as cfg_mod

    monkeypatch.setattr(
        cfg_mod,
        "get_settings",
        lambda: SimpleNamespace(db_path="nonexistent_local.db", llm_api_key=""),
    )
    from pathlib import Path
    app_path = Path(__file__).resolve().parent.parent / "ui" / "streamlit_app.py"
    at = AppTest.from_file(str(app_path), default_timeout=15).run()
    assert not at.exception

    # Click "See an example failure"
    btn = next(b for b in at.button if b.label == "See an example failure")
    btn.click().run(timeout=15)
    assert not at.exception

    metric_vals = [m.value for m in at.metric]
    assert any("₹1,82,000" in v for v in metric_vals)
    assert any("₹1,46,000" in v for v in metric_vals)
    assert any("Step 2: veg rate changed from ₹950 to ₹650" in i.value for i in at.info)

    # Open Results page
    at.sidebar.radio[0].set_value("Results").run(timeout=15)
    assert not at.exception


def test_run_held_out_score_run_result() -> None:
    from run_held_out import score_run_result

    spec = {"id": 41, "budget": 130000}
    expected = {"expected_cost": 128100, "cannot_be_done": False}
    assert score_run_result({"actual_cost": 128100, "actual_within_budget": True}, spec, expected) is True
    assert score_run_result({"actual_cost": 128000, "actual_within_budget": True}, spec, expected) is False

    spec_cbd = {"id": 57, "budget": 150000}
    expected_cbd = {"expected_cost": None, "cannot_be_done": True}
    assert score_run_result({"actual_cost": None, "actual_cannot_be_done": True}, spec_cbd, expected_cbd) is True
    assert score_run_result({"actual_cost": 100000, "actual_cannot_be_done": False}, spec_cbd, expected_cbd) is False
