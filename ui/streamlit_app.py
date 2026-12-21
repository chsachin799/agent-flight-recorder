import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

import streamlit as st

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import get_settings
from app.recorder import get_run, list_runs, replay_run


st.set_page_config(page_title="Agent Flight Recorder", layout="wide")
st.title("Agent Flight Recorder")

cfg = get_settings()
db_path = cfg.db_path

runs = list_runs(db_path)
if not runs:
    st.info("No runs recorded yet. Run `python run_demo.py --fault-step 2` first to populate the database.")
    st.stop()


def _success_badge(run: Dict[str, Any]) -> str:
    if run["status"] == "failed":
        return "❌ CRASHED"
    return "✅ SUCCESS" if run.get("success") else "❌ FAILED"


def _render_step(step: Dict[str, Any], highlight_field: Optional[str] = None) -> None:
    cache_label = "CACHED" if step.get("state", {}).get("cache_hit") else "LIVE"
    fault_label = " | ⚠️ FAULT INJECTED" if step.get("injected_fault") else ""
    header = f"Step {step['step_index']} — [{cache_label}]{fault_label}"

    with st.expander(header, expanded=True):
        st.caption("LLM Decision")
        st.json(step["llm_output"])
        if step.get("tool_name"):
            st.caption(f"Tool Call: `{step['tool_name']}`")
            st.json({"args": step.get("tool_args"), "result": step.get("tool_result")})
            if highlight_field and step.get("tool_result") and highlight_field in step["tool_result"]:
                st.success(f"Edited field `{highlight_field}` → `{step['tool_result'][highlight_field]}`")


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
    edited_field_input = st.text_input("Changed field name (optional, for highlighting)", value="veg_rate")

    if st.button("Replay from this step", type="primary"):
        try:
            edited_obj = json.loads(edited_json_str)
            new_run = replay_run(
                db_path=db_path,
                parent_run_id=run["id"],
                from_step=chosen_step["step_index"],
                edited_tool_result=edited_obj,
                edited_field=edited_field_input.strip() or None,
            )
            st.success(f"Replayed! New run_id: `{new_run['id']}` — Refresh or select it in the sidebar.")
            st.rerun()
        except Exception as exc:
            st.error(f"Replay failed: {exc}")
