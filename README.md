# Agent Flight Recorder

A flight recorder, replay debugger, and root-cause checker for tool-using LLM agents.

## Problem

When a multi-step LLM agent fails, it is hard to tell whether the failure came from a bad tool output, bad tool arguments, or a mistake in the agent's own reasoning. Without a step-by-step trace, debugging requires re-running the entire agent from scratch.

Agent Flight Recorder logs every step (LLM inputs/outputs, tool calls, tool results, and state) to SQLite, lets you replay a run from any step with edited inputs, and runs an automated root-cause checker on failed runs.

## Wedding-Catering Example

The benchmark uses a wedding-catering planning domain (`app/tasks.py`) with 40 tasks across 3 caterers (`Annapurna`, `Royal Spice`, `Saffron Feast`) and a guest list (`200` guests: `120` veg, `80` non-veg).

The agent has three deterministic tools (`app/tools.py`):
- `read_guest_list()` — returns the guest counts (`veg`, `non_veg`, `total_guests`).
- `get_caterer_rate(caterer_name)` — returns per-plate `veg_rate` and `non_veg_rate`.
- `calculator(expression)` — evaluates arithmetic expressions.

Tasks range from basic totals to minimum-plate rules, tiered discounts, veg-only service charges, GST, over-budget cases, and impossible (`cannot_be_done`) tasks (unknown/missing caterer or unknown guest count).

## Architecture

```mermaid
flowchart LR
    U["User / Batch Runner"] --> A["Catering Agent (app/agent.py)"]
    A --> L["LLM Client (Groq / Gemini)"]
    A --> T["Tools (app/tools.py)"]
    A --> R["Recorder (app/recorder.py)"]
    R --> DB[("SQLite (flight_recorder.db)")]
    DB --> UI["Streamlit UI (ui/streamlit_app.py)"]
    DB --> API["FastAPI (app/api.py)"]
    DB --> EVAL["Root Cause Checker & Eval (app/root_cause.py, evaluate.py)"]
```

## Setup and Run Commands

1. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

2. **Configure environment:**
   Copy `.env.example` to `.env` and set `LLM_PROVIDER`, `LLM_MODEL`, and `LLM_API_KEY`.

3. **Run the API server:**
   ```bash
   uvicorn app.api:app --reload
   ```

4. **Run the Streamlit UI:**
   ```bash
   streamlit run ui/streamlit_app.py
   ```

5. **Run the batch benchmark:**
   ```bash
   python run_batch.py --tasks 1-40 --delay 20
   ```
   Optional flags: `--tasks`, `--natural-only`, `--fault-only`, `--natural-repeats`, `--limit`, `--delay`.

6. **Run the root-cause evaluation:**
   ```bash
   python evaluate.py
   ```

7. **Run tests:**
   ```bash
   python -m pytest -v
   ```

## How Replay Works

`replay_run` (`app/recorder.py`) loads a recorded run and forks it from a chosen `from_step`:
- Steps before `from_step` are copied as-is.
- At `from_step`, you can optionally edit the step's `tool_result` (`edited_tool_result`).
- The agent resumes from that state and records a new child run (`parent_run_id` set) without mutating the original run or polluting the response cache.

## How the Root Cause Checker Works

`check_root_cause` (`app/root_cause.py`) receives **only** the `task`, `budget`, and recorded `steps` (never `fault_step`, `injected_fault`, `expected_cost`, `success`, or `failure_labels`):
1. **Deterministic tool re-execution:** Re-runs each recorded tool call with `inject_fault=False` and `no_cache=True`. The first mismatch with the recorded `tool_result` is reported as the root cause.
2. **LLM recomputation:** If all tool results match, makes one `LLMClient.chat(..., tools=[], no_cache=True)` call giving only the `task`, `budget`, and `tool_results` (not the agent's answer). If the recomputed `total_cost` differs from the agent's reported total, it blames the final step.
3. **Fallback:** If no mismatch is found, it returns `"unknown"` (or `"parse_error"` if no explicit `total_cost` can be parsed from the LLM response).

## Results

Evaluated with `openai/gpt-oss-20b` on Groq:
- **Natural runs:** 40 tasks × 3 = 120 runs — **112 passed**, **8 failed** (tasks 9, 33, 37).
- **Root-cause checker:**
  - Injected failures: **36 / 36**
  - Natural failures: **3 / 8**
  - Total: **39 / 44**
- **Baselines on 44 runs:**
  - First step: **15 / 44**
  - Second step: **22 / 44**
  - Last step: **9 / 44** (on the 8 natural runs, last step would score **8 / 8**)
  - Random: **12 / 44**

### Rule-Based Checker & Held-Out Evaluation (`mode="rule"`)

Added a deterministic, fail-closed rule-based checker mode (`check_root_cause(..., mode="rule")`) alongside the existing LLM checker (`mode="llm"`). It re-implements the wedding-catering task rules in code, is domain-specific, and high accuracy on tasks 1–40 is expected by design.

- **Tasks 1–40 (`flight_recorder.db`, 0 LLM calls):**
  - Injected failures: **36 / 36**
  - Natural failures: **8 / 8**
  - Total: **44 / 44**
  - False alarms on checked successful runs: **0 / 98** (**15** `cannot_be_done` runs returned `"unknown"`)
- **Held-out tasks 41–60 (`held_out_runs.db`, `openai/gpt-oss-20b` on Groq):**
  - **60 / 60** runs completed (**55 passed**, **5 failed**). (37 duplicate rows from an earlier shadowed batch were marked `excluded = 1` by creation order rather than deleted, leaving the earliest 3 runs per task.)
  - **Harness bug & fix:** An initial runner bug passed `res.get("final_answer")` (a `dict`/`None`) instead of `actual_cost` and passed `cannot_be_done` positionally as `actual_within_budget` to `check_success`, causing the first 37 completed runs to be marked failed. Fixed in `run_held_out.py` to reuse `run_batch.py`'s `check_success` signature and re-scored from recorded steps.
  - **Frozen rule-based checker on all 60 completed held-out runs (AI-assisted labels):**
    - Failures caught: **1 / 5** (caught the 1 wrong-GST arithmetic failure `068b6f8ff4ef`; the other 4 failures returned empty `final_answer` content with no `total_cost`, so the checker returned `"unknown"`).
    - `last_step` baseline on the 5 failed runs: **5 / 5**
    - False alarms on checked successful runs: **0 / 43** (**12** `"unknown"` on `cannot_be_done` tasks 57–60)

## Limitations and Future Work

- **Injected faults are only in tool results:** The checker re-runs the same deterministic tools, so 100% (36/36) on injected failures is expected by design.
- **Natural failure accuracy:** On natural failures, the checker (3/8) performs worse than the simple last-step baseline (8/8).
- **False alarms not measured:** False-positive rates on successful runs were not measured.
- **AI-assisted natural labels:** The 8 natural failure labels were created with AI assistance.
- **Small single-domain benchmark:** All 40 tasks are in one wedding-catering domain; some ambiguous tasks were found, excluded, and reworded during development.
- **Does not detect wrong tool arguments:** The checker only re-executes recorded tool calls with their recorded arguments, so wrong tool arguments are not caught.
- **Natural failures from only 3 tasks:** The 8 natural failures come from only 3 tasks (tasks 9, 33, and 37).
- **Gemini support:** Gemini support was tested only with mocks.

### Future Work

- **Deterministic rule-based recomputation:** Compute the expected total from structured task rules in code instead of asking an LLM.
- **Measure false alarms:** Measure false-positive rates on successful runs.

*Note: The code in this repository was written with AI assistance.*
