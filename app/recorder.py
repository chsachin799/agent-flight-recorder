import json
import uuid
from typing import Any, Dict, List, Optional

from app.agent import check_success, compute_expected_cost, _infer_caterer_from_task, run_catering_agent
from app.config import Settings, get_settings
from app.db import get_connection, init_db
from app.llm_client import LLMClient


def _insert_step(db_path: str, run_id: str, step: Dict[str, Any]) -> None:
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO steps (
                run_id, step_index, llm_input_json, llm_output_json,
                tool_name, tool_args_json, tool_result_json, state_json,
                injected_fault, duration_ms
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                step["step_index"],
                json.dumps(step["llm_input"]),
                json.dumps(step["llm_output"]),
                step.get("tool_name"),
                json.dumps(step["tool_args"]) if step.get("tool_args") is not None else None,
                json.dumps(step["tool_result"]) if step.get("tool_result") is not None else None,
                json.dumps(step["state"]),
                1 if step.get("injected_fault") else 0,
                step.get("duration_ms", 0),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def record_run(
    task: str,
    budget: int,
    caterer_name: Optional[str] = None,
    fault_step: Optional[int] = None,
    fault_type: Optional[str] = None,
    no_cache: bool = False,
    llm_client: Optional[LLMClient] = None,
    settings: Optional[Settings] = None,
) -> Dict[str, Any]:
    """Run the catering agent and record every step to SQLite as it happens."""
    cfg = settings or get_settings()
    init_db(cfg.db_path)
    run_id = uuid.uuid4().hex[:12]

    resolved_caterer = caterer_name or _infer_caterer_from_task(task)
    expected_cost = compute_expected_cost(resolved_caterer) if resolved_caterer else None

    conn = get_connection(cfg.db_path)
    try:
        conn.execute(
            """
            INSERT INTO runs (id, task, budget, expected_cost, fault_step, status)
            VALUES (?, ?, ?, ?, ?, 'running')
            """,
            (run_id, task, int(budget), expected_cost, fault_step),
        )
        conn.commit()
    finally:
        conn.close()

    try:
        result = run_catering_agent(
            task=task,
            budget=budget,
            caterer_name=caterer_name,
            fault_step=fault_step,
            fault_type=fault_type,
            no_cache=no_cache,
            llm_client=llm_client,
            settings=cfg,
            on_step=lambda step: _insert_step(cfg.db_path, run_id, step),
        )
        conn = get_connection(cfg.db_path)
        try:
            conn.execute(
                """
                UPDATE runs
                SET actual_cost = ?, success = ?, status = ?, final_output = ?
                WHERE id = ?
                """,
                (
                    result["actual_cost"],
                    1 if result["success"] else 0,
                    result["status"],
                    result["final_output"],
                    run_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return {"run_id": run_id, **result}
    except Exception as exc:
        conn = get_connection(cfg.db_path)
        try:
            conn.execute(
                "UPDATE runs SET status = 'failed', final_output = ? WHERE id = ?",
                (str(exc), run_id),
            )
            conn.commit()
        finally:
            conn.close()
        raise


def list_runs(db_path: str, include_excluded: bool = True) -> List[Dict[str, Any]]:
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        if include_excluded:
            rows = conn.execute("SELECT * FROM runs ORDER BY created_at DESC, rowid DESC").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM runs WHERE COALESCE(excluded, 0) = 0 ORDER BY created_at DESC, rowid DESC"
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def exclude_runs(db_path: str, run_ids: List[str], reason: str) -> int:
    """Mark runs as excluded with a reason without deleting them."""
    if not run_ids:
        return 0
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        placeholders = ",".join("?" for _ in run_ids)
        cur = conn.execute(
            f"UPDATE runs SET excluded = 1, excluded_reason = ? WHERE id IN ({placeholders})",
            [reason, *run_ids],
        )
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def get_steps(db_path: str, run_id: str) -> List[Dict[str, Any]]:
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM steps WHERE run_id = ? ORDER BY step_index ASC",
            (run_id,),
        ).fetchall()
        steps = []
        for r in rows:
            d = dict(r)
            d["llm_input"] = json.loads(d.pop("llm_input_json"))
            d["llm_output"] = json.loads(d.pop("llm_output_json"))
            d["tool_args"] = json.loads(d.pop("tool_args_json")) if d["tool_args_json"] else None
            d["tool_result"] = json.loads(d.pop("tool_result_json")) if d["tool_result_json"] else None
            d["state"] = json.loads(d.pop("state_json"))
            d["injected_fault"] = bool(d["injected_fault"])
            steps.append(d)
        return steps
    finally:
        conn.close()


def get_run(db_path: str, run_id: str) -> Optional[Dict[str, Any]]:
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        run_dict = dict(row)
        run_dict["steps"] = get_steps(db_path, run_id)
        return run_dict
    finally:
        conn.close()


def replay_run(
    db_path: str,
    parent_run_id: str,
    from_step: int,
    edited_tool_result: Optional[Dict[str, Any]] = None,
    edited_field: Optional[str] = None,
    no_cache: bool = False,
    llm_client: Optional[LLMClient] = None,
    settings: Optional[Settings] = None,
) -> Dict[str, Any]:
    """Replay a run from step N, optionally editing step N's tool result."""
    cfg = settings or get_settings()
    parent = get_run(db_path, parent_run_id)
    if parent is None:
        raise ValueError(f"Parent run not found: {parent_run_id}")

    parent_steps = parent["steps"]
    target_step = next((s for s in parent_steps if s["step_index"] == from_step), None)
    if target_step is None:
        raise ValueError(f"Step {from_step} not found in run {parent_run_id}")

    new_run_id = uuid.uuid4().hex[:12]
    edited_step_num = from_step if edited_tool_result is not None else None

    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT INTO runs (
                id, task, budget, expected_cost, fault_step, status,
                parent_run_id, replayed_from_step, edited_step, edited_field
            ) VALUES (?, ?, ?, ?, NULL, 'running', ?, ?, ?, ?)
            """,
            (
                new_run_id,
                parent["task"],
                parent["budget"],
                parent["expected_cost"],
                parent_run_id,
                from_step,
                edited_step_num,
                edited_field,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    # Reuse steps 1..from_step-1 without calling LLM or tools
    for s in parent_steps:
        if s["step_index"] < from_step:
            _insert_step(db_path, new_run_id, s)

    # Rebuild step from_step with edited_tool_result (never cached)
    new_tool_result = edited_tool_result if edited_tool_result is not None else target_step["tool_result"]
    rebuilt_messages = list(target_step["llm_input"])
    rebuilt_messages.append({"role": "assistant", "content": json.dumps(target_step["llm_output"])})
    if target_step["tool_name"]:
        rebuilt_messages.append(
            {"role": "user", "content": f"Tool {target_step['tool_name']} result: {json.dumps(new_tool_result)}"}
        )

    replayed_step = {
        "step_index": from_step,
        "llm_input": target_step["llm_input"],
        "llm_output": target_step["llm_output"],
        "tool_name": target_step["tool_name"],
        "tool_args": target_step["tool_args"],
        "tool_result": new_tool_result,
        "injected_fault": False,
        "duration_ms": 0,
        "state": {
            "step_index": from_step,
            "messages": rebuilt_messages,
            "budget": parent["budget"],
            "actual_cost": None,
            "status": "running",
        },
    }
    _insert_step(db_path, new_run_id, replayed_step)

    try:
        result = run_catering_agent(
            task=parent["task"],
            budget=parent["budget"],
            fault_step=None,
            no_cache=no_cache,
            llm_client=llm_client,
            settings=cfg,
            on_step=lambda step: _insert_step(db_path, new_run_id, step),
            start_step=from_step + 1,
            initial_messages=rebuilt_messages,
        )
        success = check_success(result["actual_cost"], parent["expected_cost"], parent["budget"])
        conn = get_connection(db_path)
        try:
            conn.execute(
                """
                UPDATE runs
                SET actual_cost = ?, success = ?, status = ?, final_output = ?
                WHERE id = ?
                """,
                (
                    result["actual_cost"],
                    1 if success else 0,
                    result["status"],
                    result["final_output"],
                    new_run_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return get_run(db_path, new_run_id)  # type: ignore[return-value]
    except Exception as exc:
        conn = get_connection(db_path)
        try:
            conn.execute(
                "UPDATE runs SET status = 'failed', final_output = ? WHERE id = ?",
                (str(exc), new_run_id),
            )
            conn.commit()
        finally:
            conn.close()
        raise


def save_failure_label(
    db_path: str,
    run_id: str,
    failure_source: str,
    true_root_cause_step: int,
    failure_type: str,
    notes: str = "",
) -> None:
    """Save a manual failure label into SQLite failure_labels table."""
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO failure_labels (
                run_id, failure_source, true_root_cause_step, failure_type, notes
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (run_id, failure_source, int(true_root_cause_step), failure_type, notes),
        )
        conn.commit()
    finally:
        conn.close()


def list_failure_labels(db_path: str) -> Dict[str, Dict[str, Any]]:
    """Return all manual failure labels keyed by run_id."""
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        rows = conn.execute("SELECT * FROM failure_labels").fetchall()
        return {r["run_id"]: dict(r) for r in rows}
    finally:
        conn.close()
