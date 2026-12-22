import argparse
import time
from typing import Optional, Tuple

from app.agent import check_success
from app.config import get_settings
from app.db import get_connection, init_db
from app.llm_client import LLMClient, RateLimitTooLongError
from app.recorder import record_run
from app.tasks import TASK_SUITE, compute_task_expected


FAULT_CONFIGS = [
    (1, "wrong_veg_count"),
    (2, "wrong_veg_rate"),
    (2, "wrong_non_veg_rate"),
]


def choose_fault_for_task(task_id: int) -> Tuple[int, str]:
    """Deterministically choose (fault_step, fault_type) for a task."""
    return FAULT_CONFIGS[int(task_id) % len(FAULT_CONFIGS)]


def mark_stale_running_as_failed(db_path: str) -> int:
    """Mark any interrupted 'running' runs as 'failed'."""
    conn = get_connection(db_path)
    try:
        cur = conn.execute("UPDATE runs SET status = 'failed' WHERE status = 'running'")
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def count_completed_runs(db_path: str, task: str, budget: int, fault_step: Optional[int]) -> int:
    """Count only status='completed' runs for (task, budget, fault_step)."""
    conn = get_connection(db_path)
    try:
        if fault_step is None:
            row = conn.execute(
                "SELECT COUNT(*) FROM runs WHERE task = ? AND budget = ? AND fault_step IS NULL AND status = 'completed' AND COALESCE(excluded, 0) = 0",
                (task, budget),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(*) FROM runs WHERE task = ? AND budget = ? AND fault_step = ? AND status = 'completed' AND COALESCE(excluded, 0) = 0",
                (task, budget, fault_step),
            ).fetchone()
        return int(row[0])
    finally:
        conn.close()


def _delete_run(db_path: str, run_id: str) -> None:
    conn = get_connection(db_path)
    try:
        conn.execute("DELETE FROM steps WHERE run_id = ?", (run_id,))
        conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))
        conn.commit()
    finally:
        conn.close()


def run_one_trial(
    spec: dict,
    fault_step: Optional[int],
    fault_type: Optional[str],
    db_path: str,
    llm_client: Optional[LLMClient] = None,
    settings=None,
) -> Optional[str]:
    expected = compute_task_expected(spec)
    res = record_run(
        task=spec["task"],
        budget=spec["budget"],
        caterer_name=spec.get("caterer"),
        fault_step=fault_step,
        fault_type=fault_type,
        no_cache=True,
        llm_client=llm_client,
        settings=settings,
    )
    if fault_step is not None and not any(s.get("injected_fault") for s in res["steps"]):
        _delete_run(db_path, res["run_id"])
        print(f"  -> SKIPPED: fault at step {fault_step} ({fault_type}) never fired for Task {spec['id']}")
        return None

    actual_success = check_success(
        res["actual_cost"],
        expected["expected_cost"],
        spec["budget"],
        actual_within_budget=res.get("actual_within_budget"),
        expected_cannot_be_done=expected["cannot_be_done"],
        actual_cannot_be_done=res.get("actual_cannot_be_done", False),
    )
    conn = get_connection(db_path)
    try:
        conn.execute(
            "UPDATE runs SET expected_cost = ?, success = ? WHERE id = ?",
            (expected["expected_cost"], 1 if actual_success else 0, res["run_id"]),
        )
        conn.commit()
    finally:
        conn.close()
    print(f"  -> run_id={res['run_id']} success={actual_success} actual={res['actual_cost']}")
    return res["run_id"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Batch runner: 3 natural runs + deterministic fault run per task.")
    parser.add_argument("--delay", type=float, default=1.5, help="Seconds to sleep between runs (rate limit)")
    parser.add_argument("--limit", type=int, default=30, help="Max tasks to run from TASK_SUITE")
    parser.add_argument("--natural-repeats", type=int, default=3, help="Natural runs per task (default: 3)")
    args = parser.parse_args()

    cfg = get_settings()
    init_db(cfg.db_path)
    stale = mark_stale_running_as_failed(cfg.db_path)
    if stale:
        print(f"Marked {stale} stale 'running' run(s) as 'failed'.")

    try:
        for spec in TASK_SUITE[: args.limit]:
            done_natural = count_completed_runs(cfg.db_path, spec["task"], spec["budget"], None)
            for trial in range(done_natural + 1, args.natural_repeats + 1):
                print(f"[NATURAL] Task {spec['id']} ({trial}/{args.natural_repeats})...")
                try:
                    run_one_trial(spec, fault_step=None, fault_type=None, db_path=cfg.db_path)
                except RateLimitTooLongError as exc:
                    print(f"Stopping batch: wait {int(exc.retry_after)}s (>120s) and resume later.")
                    return
                except Exception as exc:
                    print(f"  -> CRASHED (will retry on resume): {exc}")
                time.sleep(args.delay)

            fault_step, fault_type = choose_fault_for_task(spec["id"])
            done_fault = count_completed_runs(cfg.db_path, spec["task"], spec["budget"], fault_step)
            if done_fault == 0:
                print(f"[FAULT] Task {spec['id']} (fault_step={fault_step}, fault_type={fault_type})...")
                try:
                    run_one_trial(spec, fault_step=fault_step, fault_type=fault_type, db_path=cfg.db_path)
                except RateLimitTooLongError as exc:
                    print(f"Stopping batch: wait {int(exc.retry_after)}s (>120s) and resume later.")
                    return
                except Exception as exc:
                    print(f"  -> CRASHED (will retry on resume): {exc}")
                time.sleep(args.delay)
    except KeyboardInterrupt:
        mark_stale_running_as_failed(cfg.db_path)
        print("\nInterrupted (Ctrl+C). Marked any running runs as failed. Resume anytime.")


if __name__ == "__main__":
    main()
