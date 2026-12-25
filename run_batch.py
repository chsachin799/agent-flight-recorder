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


def choose_fault_for_task(spec_or_id) -> Optional[Tuple[int, str]]:
    """Deterministically choose (fault_step, fault_type) for a task, or None if no fault applies."""
    if isinstance(spec_or_id, dict):
        if spec_or_id.get("cannot_be_done"):
            return None
        task_id = int(spec_or_id["id"])
        configs = (
            [c for c in FAULT_CONFIGS if c[1] != "wrong_non_veg_rate"]
            if spec_or_id.get("all_veg")
            else FAULT_CONFIGS
        )
        return configs[task_id % len(configs)]
    return FAULT_CONFIGS[int(spec_or_id) % len(FAULT_CONFIGS)]


def is_fault_skipped(db_path: str, task_id: int, fault_step: int, fault_type: str) -> bool:
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT 1 FROM skipped_faults WHERE task_id = ? AND fault_step = ? AND fault_type = ?",
            (task_id, fault_step, fault_type),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def record_skipped_fault(db_path: str, task_id: int, fault_step: int, fault_type: str, reason: str) -> None:
    conn = get_connection(db_path)
    try:
        conn.execute(
            "INSERT OR REPLACE INTO skipped_faults (task_id, fault_step, fault_type, reason) VALUES (?, ?, ?, ?)",
            (task_id, fault_step, fault_type, reason),
        )
        conn.commit()
    finally:
        conn.close()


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
        record_skipped_fault(db_path, int(spec["id"]), fault_step, fault_type or "", "never fired")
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
    excluded = 1 if (fault_step is not None and actual_success) else 0
    excluded_reason = "fault had no effect" if excluded else None
    conn = get_connection(db_path)
    try:
        conn.execute(
            "UPDATE runs SET expected_cost = ?, success = ?, excluded = ?, excluded_reason = ? WHERE id = ?",
            (expected["expected_cost"], 1 if actual_success else 0, excluded, excluded_reason, res["run_id"]),
        )
        conn.commit()
    finally:
        conn.close()
    print(f"  -> run_id={res['run_id']} success={actual_success} actual={res['actual_cost']}")
    return res["run_id"]


def parse_task_ids(tasks_arg: str) -> set[int]:
    """Parse a task ID specification like '31-40' or '1,3,5-8' into a set of ints."""
    ids: set[int] = set()
    for part in tasks_arg.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_s, end_s = part.split("-", 1)
            ids.update(range(int(start_s), int(end_s) + 1))
        else:
            ids.add(int(part))
    return ids


def main() -> None:
    parser = argparse.ArgumentParser(description="Batch runner: 3 natural runs + deterministic fault run per task.")
    parser.add_argument("--delay", type=float, default=1.5, help="Seconds to sleep between runs (rate limit)")
    parser.add_argument("--limit", type=int, default=30, help="Max tasks to run from TASK_SUITE")
    parser.add_argument("--natural-repeats", type=int, default=3, help="Natural runs per task (default: 3)")
    parser.add_argument("--tasks", type=str, default=None, help="Task IDs to run (e.g. '31-40' or '1,5,10-12')")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument("--natural-only", action="store_true", help="Run only natural runs")
    mode_group.add_argument("--fault-only", action="store_true", help="Run only fault runs")
    args = parser.parse_args()

    cfg = get_settings()
    init_db(cfg.db_path)
    stale = mark_stale_running_as_failed(cfg.db_path)
    if stale:
        print(f"Marked {stale} stale 'running' run(s) as 'failed'.")

    if args.tasks is not None:
        target_ids = parse_task_ids(args.tasks)
        selected_tasks = [spec for spec in TASK_SUITE if spec["id"] in target_ids]
    else:
        selected_tasks = TASK_SUITE[: args.limit]

    try:
        for spec in selected_tasks:
            if not args.fault_only:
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

            if not args.natural_only:
                fault_cfg = choose_fault_for_task(spec)
                if fault_cfg is not None:
                    fault_step, fault_type = fault_cfg
                    done_fault = count_completed_runs(cfg.db_path, spec["task"], spec["budget"], fault_step)
                    if done_fault == 0 and not is_fault_skipped(cfg.db_path, int(spec["id"]), fault_step, fault_type):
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
