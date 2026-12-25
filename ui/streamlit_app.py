import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

import streamlit as st

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import get_settings
from app.recorder import get_run, list_failure_labels, list_runs, replay_run, save_failure_label


st.set_page_config(page_title="Agent Flight Recorder", layout="wide")
st.title("Agent Flight Recorder")

cfg = get_settings()
import os
db_path = cfg.db_path if os.path.exists(cfg.db_path) else "data/sample_flight_recorder.db"

runs = list_runs(db_path)
if not runs:
    st.info("No runs recorded yet. Run `python run_demo.py --fault-step 2` first to populate the database.")
    st.stop()


def _success_badge(run: Dict[str, Any]) -> str:
    if run["status"] == "failed":
        return "❌ CRASHED"
    return "✅ SUCCESS" if run.get("success") else "❌ FAILED"


def _render_step(step: Dict[str, Any], highlight_field: Optional[str] = None, hide_fault_info: bool = False) -> None:
    cache_label = "CACHED" if step.get("state", {}).get("cache_hit") else "LIVE"
    fault_label = "" if hide_fault_info else (" | ⚠️ FAULT INJECTED" if step.get("injected_fault") else "")
    header = f"Step {step['step_index']} — [{cache_label}]{fault_label}"

    with st.expander(header, expanded=True):
        st.caption("LLM Decision")
        st.json(step["llm_output"])
        if step.get("tool_name"):
            st.caption(f"Tool Call: `{step['tool_name']}`")
            st.json({"args": step.get("tool_args"), "result": step.get("tool_result")})
            if highlight_field and step.get("tool_result") and highlight_field in step["tool_result"]:
                st.success(f"Edited field `{highlight_field}` → `{step['tool_result'][highlight_field]}`")


page = st.sidebar.radio("Page", ["Timeline & Replay", "Label Failures"])

if page == "Label Failures":
    st.subheader("Manual Failure Labeling (Injected Fault Info Hidden)")
    failed_runs = [
        r for r in runs if r["status"] == "completed" and not r.get("success") and not r.get("excluded")
    ]
    if not failed_runs:
        st.info("No failed runs to label.")
        st.stop()

    existing_labels = list_failure_labels(db_path)
    label_options = {
        f"{r['id']} | {'🏷️ LABELED' if r['id'] in existing_labels else 'UNLABELED'} | {r['task'][:40]}": r["id"]
        for r in failed_runs
    }
    chosen_fail_label = st.selectbox("Select Failed Run", list(label_options.keys()))
    fail_run = get_run(db_path, label_options[chosen_fail_label])
    if fail_run:
        st.write(f"**Task:** {fail_run['task']} | **Budget:** ₹{fail_run['budget']} | **Actual:** ₹{fail_run['actual_cost']}")
        for s in fail_run["steps"]:
            _render_step(s, hide_fault_info=True)

        prev = existing_labels.get(fail_run["id"], {})
        with st.form("label_form"):
            max_s = max(1, len(fail_run["steps"]))
            root_step = st.number_input("True Root Cause Step", min_value=1, max_value=max_s, value=int(prev.get("true_root_cause_step", 1)))
            ftype = st.selectbox("Failure Type", ["wrong_tool_value", "bad_math", "hallucinated_arg", "wrong_verdict", "other"])
            notes = st.text_input("Notes", value=prev.get("notes", ""))
            if st.form_submit_button("Save Label"):
                source = "injected" if fail_run.get("fault_step") is not None else "natural"
                save_failure_label(db_path, fail_run["id"], source, int(root_step), ftype, notes)
                st.success(f"Saved label for `{fail_run['id']}`!")
    st.stop()

# Sidebar: Run selector
run_options = {
    f"{r['id']} | {_success_badge(r)} | ₹{r.get('actual_cost') or '-'} / ₹{r['budget']}": r["id"]
    for r in runs
}
selected_label = st.sidebar.selectbox("Select Run", list(run_options.keys()))
selected_run_id = run_options[selected_label]
run = get_run(db_path, selected_run_id)

if run is None:
    st.error("Run not found.")
    st.stop()

# Run summary header
col1, col2, col3, col4 = st.columns(4)
col1.metric("Status", _success_badge(run))
col2.metric("Actual Cost", f"₹{run['actual_cost']}" if run["actual_cost"] is not None else "N/A")
col3.metric("Expected Cost", f"₹{run['expected_cost']}" if run["expected_cost"] is not None else "N/A")
col4.metric("Budget", f"₹{run['budget']}")

# Side-by-side comparison if this run is a replay
if run.get("parent_run_id"):
    parent = get_run(db_path, run["parent_run_id"])
    if parent:
        st.subheader(
            f"Comparison: Original (`{parent['id']}`) vs Replayed (`{run['id']}` from Step {run['replayed_from_step']})"
        )
        left, right = st.columns(2)
        with left:
            st.markdown(f"**Original Run** — {_success_badge(parent)} (₹{parent['actual_cost']})")
            for s in parent["steps"]:
                _render_step(s)
        with right:
            st.markdown(f"**Replayed Run** — {_success_badge(run)} (₹{run['actual_cost']})")
            for s in run["steps"]:
                hl = run.get("edited_field") if s["step_index"] == run.get("edited_step") else None
                _render_step(s, highlight_field=hl)
else:
    st.subheader(f"Timeline for `{run['id']}`")
    for s in run["steps"]:
        _render_step(s)

# Edit & Replay section
st.divider()
st.subheader("Edit Step & Replay")
tool_steps = [s for s in run["steps"] if s.get("tool_name")]
if not tool_steps:
    st.info("No tool steps available to replay.")
else:
    step_choices = {f"Step {s['step_index']}: {s['tool_name']}": s for s in tool_steps}
    chosen_label = st.selectbox("Select step to edit & replay from", list(step_choices.keys()))
    chosen_step = step_choices[chosen_label]

    edited_json_str = st.text_area(
        "Edited tool_result (JSON)",
        value=json.dumps(chosen_step["tool_result"], indent=2),
        height=150,
    )

    if st.button("Replay from this step", type="primary"):
        try:
            edited_obj = json.loads(edited_json_str)
            orig_obj = chosen_step.get("tool_result") or {}
            changed_keys = [
                k for k in set(orig_obj.keys()) | set(edited_obj.keys())
                if orig_obj.get(k) != edited_obj.get(k)
            ]
            detected_field = ", ".join(sorted(changed_keys)) if changed_keys else None
            if not cfg.llm_api_key:
                st.error("Replay requires LLM_API_KEY to be configured in .env or environment variables.")
                st.stop()
            new_run = replay_run(
                db_path=db_path,
                parent_run_id=run["id"],
                from_step=chosen_step["step_index"],
                edited_tool_result=edited_obj,
                edited_field=detected_field,
            )
            st.success(f"Replayed! New run_id: `{new_run['id']}` — Refresh or select it in the sidebar.")
            st.rerun()
        except Exception as exc:
            st.error(f"Replay failed: {exc}")
