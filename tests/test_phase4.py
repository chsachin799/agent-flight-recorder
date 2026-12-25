from pathlib import Path
from typing import Any, Dict

from app.agent import check_success
from app.config import Settings
from app.db import get_connection, init_db
from app.llm_client import LLMClient
from app.recorder import list_failure_labels, save_failure_label
from app.tasks import TASK_SUITE, compute_task_expected
from run_batch import count_completed_runs


def test_task_suite_has_30_tasks_and_computes_ground_truth() -> None:
    assert len(TASK_SUITE) == 40
    for spec in TASK_SUITE:
        res = compute_task_expected(spec)
        if spec.get("cannot_be_done"):
            assert res["cannot_be_done"] is True
            assert res["expected_cost"] is None
        else:
            assert res["cannot_be_done"] is False
            assert isinstance(res["expected_cost"], int)
            assert res["expected_cost"] > 0


def test_check_success_over_budget_and_cannot_be_done() -> None:
    # Over-budget task succeeds when agent reports exact cost and within_budget=False
    assert check_success(146000, 146000, 140000, actual_within_budget=False) is True
    assert check_success(146000, 146000, 140000, actual_within_budget=True) is False

    # cannot_be_done task succeeds when agent reports cannot_be_done=True
    assert check_success(None, None, 150000, expected_cannot_be_done=True, actual_cannot_be_done=True) is True
    assert check_success(146000, None, 150000, expected_cannot_be_done=True, actual_cannot_be_done=False) is False


def test_save_and_list_failure_labels(tmp_path: Path) -> None:
    db_path = str(tmp_path / "labels.db")
    save_failure_label(db_path, "run_abc", "natural", 2, "bad_math", "Wrong multiplication")
    labels = list_failure_labels(db_path)
    assert "run_abc" in labels
    assert labels["run_abc"]["true_root_cause_step"] == 2
    assert labels["run_abc"]["failure_source"] == "natural"


def test_http_429_retries_with_retry_after(tmp_path: Path, monkeypatch: Any) -> None:
    calls = {"n": 0}
    slept = []

    class _FakeResp:
        def __init__(self, status_code: int, headers: Dict[str, str], payload: Dict[str, Any]) -> None:
            self.status_code = status_code
            self.headers = headers
            self._payload = payload

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def json(self) -> Dict[str, Any]:
            return self._payload

    class _FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> "_FakeClient":
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def post(self, url: str, **kwargs: Any) -> _FakeResp:
            calls["n"] += 1
            if calls["n"] == 1:
                return _FakeResp(429, {"retry-after": "0.1"}, {})
            return _FakeResp(200, {}, {"choices": [{"message": {"content": '{"action": "final_answer", "total_cost": 1}'}}]})

    monkeypatch.setattr("app.llm_client.httpx.Client", _FakeClient)
    monkeypatch.setattr("app.llm_client.time.sleep", lambda s: slept.append(s))

    client = LLMClient(settings=Settings(llm_provider="groq", llm_api_key="k", db_path=str(tmp_path / "r.db")))
    res = client.chat([{"role": "user", "content": "Hi"}], [], no_cache=True)
    assert res["action"] == "final_answer"
    assert calls["n"] == 2
    assert slept == [0.1]


def test_resume_counts_only_non_failed_runs(tmp_path: Path) -> None:
    db_path = str(tmp_path / "resume.db")
    init_db(db_path)
    conn = get_connection(db_path)
    conn.execute(
        "INSERT INTO runs (id, task, budget, fault_step, status) VALUES ('r1', 'T1', 100, NULL, 'completed')"
    )
    conn.execute(
        "INSERT INTO runs (id, task, budget, fault_step, status) VALUES ('r2', 'T1', 100, NULL, 'failed')"
    )
    conn.commit()
    conn.close()

    assert count_completed_runs(db_path, "T1", 100, None) == 1


def test_deterministic_fault_spread_and_skip_unfired(tmp_path: Path, capsys: Any) -> None:
    from run_batch import choose_fault_for_task, run_one_trial
    from app.recorder import list_runs

    # Deterministic per task_id
    assert choose_fault_for_task(1) == choose_fault_for_task(1)
    assert len({choose_fault_for_task(i) for i in range(1, 4)}) == 3

    # Fault at step 5 on a 4-step run never fires -> skipped and reported
    db_path = str(tmp_path / "skip_unfired.db")
    init_db(db_path)
    settings = Settings(db_path=db_path, max_steps=6)

    def _fast_final(payload: Dict[str, Any]) -> Dict[str, Any]:
        return {"action": "final_answer", "total_cost": 146000, "within_budget": True, "summary": "Done"}

    client = LLMClient(settings=settings, transport_fn=_fast_final)
    res_id = run_one_trial(
        TASK_SUITE[0],
        fault_step=5,
        fault_type="wrong_calc_result",
        db_path=db_path,
        llm_client=client,
        settings=settings,
    )
    assert res_id is None
    assert len(list_runs(db_path)) == 0
    captured = capsys.readouterr()
    assert "never fired" in captured.out


def test_stale_running_marked_failed_and_not_counted(tmp_path: Path) -> None:
    from run_batch import mark_stale_running_as_failed

    db_path = str(tmp_path / "stale.db")
    init_db(db_path)
    conn = get_connection(db_path)
    conn.execute("INSERT INTO runs (id, task, budget, fault_step, status) VALUES ('r1', 'T1', 100, NULL, 'running')")
    conn.execute("INSERT INTO runs (id, task, budget, fault_step, status) VALUES ('r2', 'T1', 100, NULL, 'completed')")
    conn.commit()
    conn.close()

    assert count_completed_runs(db_path, "T1", 100, None) == 1
    assert mark_stale_running_as_failed(db_path) == 1
    assert count_completed_runs(db_path, "T1", 100, None) == 1


def test_http_429_over_120s_raises_without_sleeping(tmp_path: Path, monkeypatch: Any) -> None:
    import pytest
    from app.llm_client import RateLimitTooLongError

    slept = []

    class _FakeResp:
        status_code = 429
        headers = {"retry-after": "150"}
        text = '{"error": {"message": "Rate limit reached"}}'

        def json(self) -> Dict[str, Any]:
            return {"error": {"message": "Rate limit reached"}}

    class _FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> "_FakeClient":
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def post(self, url: str, **kwargs: Any) -> _FakeResp:
            return _FakeResp()

    monkeypatch.setattr("app.llm_client.httpx.Client", _FakeClient)
    monkeypatch.setattr("app.llm_client.time.sleep", lambda s: slept.append(s))

    client = LLMClient(settings=Settings(llm_provider="groq", llm_api_key="k", db_path=str(tmp_path / "r2.db")))
    with pytest.raises(RateLimitTooLongError):
        client.chat([{"role": "user", "content": "Hi"}], [], no_cache=True)
    assert slept == []
