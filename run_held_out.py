import dataclasses
import os
import sqlite3
import time

os.environ.setdefault("LLM_PROVIDER", "groq")
os.environ.setdefault("LLM_MODEL", "openai/gpt-oss-20b")

from app.agent import check_success
from app.config import get_settings
from app.db import init_db
from app.held_out_tasks import HELD_OUT_TASK_SUITE, compute_task_expected
from app.recorder import record_run


def score_run_result(res: dict, spec: dict, expected: dict) -> bool:
    """Score a recorded run using the exact same check_success call as run_batch.py."""
    return check_success(
        res.get("actual_cost"),
        expected["expected_cost"],
        spec["budget"],
        actual_within_budget=res.get("actual_within_budget"),
        expected_cannot_be_done=expected["cannot_be_done"],
        actual_cannot_be_done=res.get("actual_cannot_be_done", False),
    )


def main() -> None:
    db_path = "held_out_runs.db"
    init_db(db_path)
    settings = dataclasses.replace(get_settings(), db_path=db_path)

    for spec in HELD_OUT_TASK_SUITE:
        expected = compute_task_expected(spec)
        for rep in range(1, 4):
            try:
                res = record_run(
                    task=spec["task"],
                    budget=spec["budget"],
                    caterer_name=spec.get("caterer"),
                    no_cache=True,
                    settings=settings,
                )
                actual_success = score_run_result(res, spec, expected)
                rid = res.get("run_id")
                conn = sqlite3.connect(db_path)
                conn.execute(
                    "UPDATE runs SET expected_cost = ?, success = ? WHERE id = ?",
                    (expected["expected_cost"], 1 if actual_success else 0, rid),
                )
                conn.commit()
                conn.close()
                print(f"Task {spec['id']} rep {rep}: success={actual_success}, status={res.get('status')}, run_id={rid}", flush=True)
            except Exception as e:
                print(f"Task {spec['id']} rep {rep}: ERROR {e}", flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
