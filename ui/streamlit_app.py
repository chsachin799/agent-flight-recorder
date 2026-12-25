import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings
from app.recorder import get_run, list_runs, replay_run

st.set_page_config(page_title="Agent Flight Recorder", layout="wide")

cfg = get_settings()
db_path = cfg.db_path if os.path.exists(cfg.db_path) else "data/sample_flight_recorder.db"

EXAMPLE_REPLAY_ID = "21e50825c151"


def _fmt_inr(amount: Optional[int]) -> str:
    if amount is None:
        return "N/A"
    s = str(abs(int(amount)))
    if len(s) <= 3:
        res = s
    else:
        res = s[-3:]
        s = s[:-3]
        while len(s) > 2:
            res = s[-2:] + "," + res
            s = s[:-2]
        res = s + "," + res
    return f"-₹{res}" if amount < 0 else f"₹{res}"


def _short_task_name(task: str, max_len: int = 44) -> str:
    t = task.strip()
    return t if len(t) <= max_len else t[: max_len - 1].rstrip() + "…"


def _step_title(step: Dict[str, Any]) -> str:
    tool = step.get("tool_name")
    if tool == "read_guest_list":
        return "Read guest list"
    if tool == "get_caterer_rate":
        return "Get caterer rate"
    if tool == "calculator":
        return "Calculate total"
    return "Final answer"


def _step_summary(step: Dict[str, Any]) -> str:
    tool = step.get("tool_name")
    res = step.get("tool_result") or {}
    if tool == "read_guest_list" and isinstance(res, dict):
        return f"{res.get('total_guests', '?')} guests ({res.get('veg', '?')} veg, {res.get('non_veg', '?')} non-veg)"
    if tool == "get_caterer_rate" and isinstance(res, dict):
        return f"{res.get('caterer', '')}: veg {_fmt_inr(res.get('veg_rate'))}, non-veg {_fmt_inr(res.get('non_veg_rate'))}"
    if tool == "calculator" and isinstance(res, dict):
        return f"{res.get('expression', '')} = {res.get('result', '')}"
    out = step.get("llm_output") or {}
    if isinstance(out, dict) and out.get("total_cost") is not None:
        return f"Final total: {_fmt_inr(out.get('total_cost'))}"
    return "Completed step"


def _diff_summary(parent: Dict[str, Any], child: Dict[str, Any]) -> Optional[str]:
    step_idx = child.get("replayed_from_step")
    if step_idx is None:
        return None
    p_step = next((s for s in parent.get("steps", []) if s["step_index"] == step_idx), None)
    c_step = next((s for s in child.get("steps", []) if s["step_index"] == step_idx), None)
    if not p_step or not c_step:
        return f"Replayed from Step {step_idx}"
    p_res = p_step.get("tool_result") or {}
    c_res = c_step.get("tool_result") or {}
    if isinstance(p_res, dict) and isinstance(c_res, dict):
        for k in c_res:
            if p_res.get(k) != c_res.get(k):
                label = k.replace("_", " ")
                old_v = _fmt_inr(p_res[k]) if isinstance(p_res.get(k), (int, float)) else p_res.get(k)
                new_v = _fmt_inr(c_res[k]) if isinstance(c_res.get(k), (int, float)) else c_res.get(k)
                return f"Step {step_idx}: {label} changed from {old_v} to {new_v}"
    return f"Replayed from Step {step_idx}"


def _render_timeline(run: Dict[str, Any], changed_step: Optional[int] = None) -> None:
    for s in run.get("steps", []):
        idx = s["step_index"]
        title = _step_title(s)
        summary = _step_summary(s)
        is_changed = changed_step is not None and idx == changed_step
        is_fault = bool(s.get("injected_fault"))

        cols = st.columns([2.6, 4.8, 1.6])
        cols[0].markdown(f"**{idx}. {title}**")
        cols[1].write(summary)
        if is_changed:
            cols[2].markdown(":green[**Changed**]")
        elif is_fault:
            cols[2].markdown(":red[**Fault**]")
        else:
            cols[2].markdown("OK")

        if is_fault:
            st.caption("Fault injected at this step (simulated tool error).")

        with st.expander(f"Technical details (Step {idx})", expanded=False):
            st.json(
                {
                    "llm_output": s.get("llm_output"),
                    "tool_name": s.get("tool_name"),
                    "tool_args": s.get("tool_args"),
                    "tool_result": s.get("tool_result"),
                }
            )


def _render_results_page() -> None:
    st.header("Evaluation Results")
    st.write("Evaluated with `openai/gpt-oss-20b` on Groq across 40 wedding-catering tasks.")

    c1, c2, c3 = st.columns(3)
    with c1:
        st.metric("Natural runs (40 × 3)", "112 / 120 passed")
        st.caption("8 failed (tasks 9, 33, 37)")
    with c2:
        st.metric("Checker: Injected", "36 / 36")
        st.caption("100%")
    with c3:
        st.metric("Checker: Natural", "3 / 8")
        st.caption("39 / 44 total")

    st.subheader("Baselines (44 failed runs)")
    b1, b2, b3, b4 = st.columns(4)
    b1.metric("First step", "15 / 44")
    b2.metric("Second step", "22 / 44")
    with b3:
        st.metric("Last step", "9 / 44")
        st.caption("8 / 8 on natural")
    b4.metric("Random", "12 / 44")

    st.subheader("Limitations")
    st.markdown(
        """
- **Injected faults are only in tool results:** The checker re-runs the same deterministic tools, so 36/36 on injected failures is expected by design.
- **Natural failures:** On the 8 natural failures, the checker (3/8) scores lower than the simple last-step baseline (8/8).
- **Wrong tool arguments:** The checker only re-runs recorded tool calls with their recorded arguments, so wrong arguments are not caught.
- **Small benchmark:** The 8 natural failures come from only 3 tasks in one wedding-catering domain, and natural labels were AI-assisted.
- **False alarms not measured:** False-positive rates on successful runs were not measured.
- **Gemini support:** Tested only with mocks.
"""
    )


# Sidebar navigation and run selector (no IDs, no labeling page)
runs = list_runs(db_path, include_excluded=False)
page = st.sidebar.radio("View", ["Explorer", "Results"])

if page == "Results":
    _render_results_page()
    st.stop()

if not runs:
    st.warning("No runs found in the database.")
    st.stop()

if "selected_run_id" not in st.session_state:
    st.session_state["selected_run_id"] = None

run_labels: Dict[str, str] = {}
for r in runs:
    status_word = "Passed" if r.get("success") else "Failed"
    suffix = " (Replay)" if r.get("parent_run_id") else ""
    run_labels[r["id"]] = f"{_short_task_name(r['task'])} — {status_word}{suffix}"

placeholder = "— Choose a run —"
options = [placeholder] + list(run_labels.values())
label_to_id = {v: k for k, v in run_labels.items()}
current_id = st.session_state["selected_run_id"]
current_idx = 0
if current_id and current_id in run_labels:
    current_idx = options.index(run_labels[current_id])

selected_label = st.sidebar.selectbox("Select a run", options=options, index=current_idx)
st.session_state["selected_run_id"] = None if selected_label == placeholder else label_to_id[selected_label]

# Home header
st.title("Agent Flight Recorder")
st.write(
    "Record every step an AI agent takes, compare failed runs against fixed replays, and see which step caused the failure."
)

if any(r["id"] == EXAMPLE_REPLAY_ID for r in runs):
    st.button(
        "See an example failure",
        type="primary",
        on_click=lambda: st.session_state.__setitem__("selected_run_id", EXAMPLE_REPLAY_ID),
    )

if not st.session_state["selected_run_id"]:
    st.subheader("How it works")
    st.markdown(
        """
1. **Record:** Every LLM output, tool call, and tool result is saved step by step.
2. **Replay:** Edit a single step's tool result and re-run from that point without mutating the original run.
3. **Check:** Automatically pinpoint which step caused a failure.
"""
    )
    st.stop()

run = get_run(db_path, st.session_state["selected_run_id"])
if not run:
    st.error("Run not found.")
    st.stop()

parent = get_run(db_path, run["parent_run_id"]) if run.get("parent_run_id") else None

if parent:
    c1, c2 = st.columns(2)
    with c1:
        orig_status = "Passed" if parent.get("success") else "Failed"
        st.metric("Original", f"{orig_status} {_fmt_inr(parent.get('actual_cost'))}")
    with c2:
        fix_status = "Passed" if run.get("success") else "Failed"
        st.metric("Fixed", f"{fix_status} {_fmt_inr(run.get('actual_cost'))}")
        st.caption(f"Budget {_fmt_inr(run.get('budget'))}")

    diff_line = _diff_summary(parent, run)
    if diff_line:
        st.info(diff_line)

    t1, t2 = st.columns(2)
    with t1:
        st.subheader("Original")
        _render_timeline(parent)
    with t2:
        st.subheader("Fixed")
        _render_timeline(run, changed_step=run.get("replayed_from_step"))
else:
    status_word = "Passed" if run.get("success") else "Failed"
    c1, c2, c3 = st.columns(3)
    c1.metric("Status", status_word)
    c2.metric("Actual Cost", _fmt_inr(run.get("actual_cost")))
    c3.metric("Budget", _fmt_inr(run.get("budget")))

    st.subheader("Step Timeline")
    _render_timeline(run)

with st.expander("Replay & Edit", expanded=False):
    if not cfg.llm_api_key:
        st.info("View-only demo: set `LLM_API_KEY` in `.env` to run live replays.")
    else:
        step_indices = [s["step_index"] for s in run.get("steps", [])]
        if step_indices:
            default_step = run.get("replayed_from_step") or run.get("fault_step")
            default_idx = step_indices.index(default_step) if default_step in step_indices else 0
            from_step = st.selectbox("Replay from step", step_indices, index=default_idx)
            target = next(s for s in run["steps"] if s["step_index"] == from_step)
            edited_raw = st.text_area(
                "Edit tool_result (JSON)",
                value=json.dumps(target.get("tool_result") or {}, indent=2),
                height=140,
            )
            if st.button("Run Replay"):
                edited_obj = json.loads(edited_raw) if edited_raw.strip() else None
                new_run = replay_run(
                    db_path,
                    run["id"],
                    from_step=from_step,
                    edited_tool_result=edited_obj,
                    edited_field="tool_result" if edited_obj is not None else None,
                )
                st.session_state["selected_run_id"] = new_run["id"]
                st.rerun()
