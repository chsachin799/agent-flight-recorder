import json
import time
from typing import Any, Callable, Dict, List, Optional

from app.config import Settings, get_settings
from app.llm_client import LLMClient
from app.tools import CATERER_RATES, TOOL_SCHEMAS, execute_tool, get_caterer_rate, read_guest_list


SYSTEM_PROMPT = """You are a wedding catering planner agent.
Your job is to calculate the total catering cost in integer rupees and check if it is within the given budget.

You have 3 tools:
1. read_guest_list() -> returns total_guests, veg, non_veg
2. get_caterer_rate(caterer_name) -> returns veg_rate, non_veg_rate in integer rupees
3. calculator(expression) -> evaluates an arithmetic expression and returns integer result

Respond ONLY with valid JSON in one of three formats:
To call a tool:
{"thought": "...", "action": "tool_call", "tool_name": "...", "tool_args": {...}}

To finish with a cost:
{"thought": "...", "action": "final_answer", "total_cost": 123456, "within_budget": true, "summary": "..."}

If the task cannot be completed due to missing, unknown, or ambiguous information:
{"thought": "...", "action": "cannot_be_done", "reason": "..."}
"""


def compute_expected_cost(caterer_name: str) -> int:
    """Compute ground-truth expected cost in integer rupees from guest list and caterer rate."""
    guests = read_guest_list()
    rates = get_caterer_rate(caterer_name)
    return int(guests["veg"]) * int(rates["veg_rate"]) + int(guests["non_veg"]) * int(rates["non_veg_rate"])


def _infer_caterer_from_task(task: str) -> Optional[str]:
    task_lower = task.lower()
    for name in CATERER_RATES:
        if name in task_lower:
            return name
    return None


def check_success(
    actual_cost: Optional[int],
    expected_cost: Optional[int],
    budget: int,
    actual_within_budget: Optional[bool] = None,
    expected_cannot_be_done: bool = False,
    actual_cannot_be_done: bool = False,
) -> bool:
    """Code-based success check: exact cost + within_budget verdict, or cannot_be_done."""
    if expected_cannot_be_done:
        return bool(actual_cannot_be_done)
    if actual_cannot_be_done:
        return False
    if actual_cost is None or expected_cost is None:
        return False
    cost_ok = int(actual_cost) == int(expected_cost)
    expected_within = int(expected_cost) <= int(budget)
    if actual_within_budget is None:
        return cost_ok and expected_within
    return cost_ok and (bool(actual_within_budget) == expected_within)


def run_catering_agent(
    task: str,
    budget: int,
    caterer_name: Optional[str] = None,
    fault_step: Optional[int] = None,
    fault_type: Optional[str] = None,
    no_cache: bool = False,
    llm_client: Optional[LLMClient] = None,
    settings: Optional[Settings] = None,
    on_step: Optional[Callable[[Dict[str, Any]], None]] = None,
    start_step: int = 1,
    initial_messages: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """Run the wedding catering planner agent (max 6 steps)."""
    cfg = settings or get_settings()
    client = llm_client or LLMClient(settings=cfg)

    resolved_caterer = caterer_name or _infer_caterer_from_task(task)
    expected_cost = compute_expected_cost(resolved_caterer) if resolved_caterer else None

    messages: List[Dict[str, str]] = (
        list(initial_messages)
        if initial_messages is not None
        else [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Task: {task}\nBudget: {int(budget)} INR"},
        ]
    )

    steps: List[Dict[str, Any]] = []
    actual_cost: Optional[int] = None
    actual_within_budget: Optional[bool] = None
    actual_cannot_be_done: bool = False
    final_output: str = ""
    status = "failed"

    for step_index in range(start_step, cfg.max_steps + 1):
        t0 = time.perf_counter()
        llm_input = list(messages)
        decision = client.chat(messages=llm_input, tools=TOOL_SCHEMAS, no_cache=no_cache)
        cache_hit = bool(getattr(client, "last_cache_hit", False))
        action = decision.get("action")

        if action in ("final_answer", "cannot_be_done"):
            if action == "cannot_be_done":
                actual_cannot_be_done = True
                final_output = str(decision.get("reason", "cannot_be_done"))
            else:
                actual_cost = int(decision["total_cost"]) if "total_cost" in decision else None
                actual_within_budget = decision.get("within_budget")
                final_output = str(decision.get("summary", ""))
            status = "completed"
            state_snapshot = {
                "step_index": step_index,
                "messages": list(messages),
                "budget": int(budget),
                "actual_cost": actual_cost,
                "status": status,
                "cache_hit": cache_hit,
            }
            step_record = {
                "step_index": step_index,
                "llm_input": llm_input,
                "llm_output": decision,
                "tool_name": None,
                "tool_args": None,
                "tool_result": None,
                "injected_fault": False,
                "duration_ms": int((time.perf_counter() - t0) * 1000),
                "state": state_snapshot,
            }
            steps.append(step_record)
            if on_step is not None:
                on_step(step_record)
            break

        tool_name = decision.get("tool_name")
        tool_args = decision.get("tool_args") or {}
        inject_fault = fault_step is not None and step_index == fault_step

        tool_result = execute_tool(
            tool_name=tool_name,
            args=tool_args,
            db_path=cfg.db_path,
            no_cache=no_cache,
            inject_fault=inject_fault,
            fault_type=fault_type,
        )

        messages.append({"role": "assistant", "content": json.dumps(decision)})
        messages.append({"role": "user", "content": f"Tool {tool_name} result: {json.dumps(tool_result)}"})

        state_snapshot = {
            "step_index": step_index,
            "messages": list(messages),
            "budget": int(budget),
            "actual_cost": actual_cost,
            "status": "running",
            "cache_hit": cache_hit,
        }
        step_record = {
            "step_index": step_index,
            "llm_input": llm_input,
            "llm_output": decision,
            "tool_name": tool_name,
            "tool_args": tool_args,
            "tool_result": tool_result,
            "injected_fault": inject_fault and "error" not in tool_result,
            "duration_ms": int((time.perf_counter() - t0) * 1000),
            "state": state_snapshot,
        }
        steps.append(step_record)
        if on_step is not None:
            on_step(step_record)

    success = check_success(
        actual_cost,
        expected_cost,
        int(budget),
        actual_within_budget=actual_within_budget,
        actual_cannot_be_done=actual_cannot_be_done,
    )
    return {
        "task": task,
        "budget": int(budget),
        "expected_cost": int(expected_cost) if expected_cost is not None else None,
        "actual_cost": actual_cost,
        "actual_within_budget": actual_within_budget,
        "actual_cannot_be_done": actual_cannot_be_done,
        "success": success,
        "fault_step": fault_step,
        "status": status,
        "final_output": final_output,
        "steps": steps,
    }
