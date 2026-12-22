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
