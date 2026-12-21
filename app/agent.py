import json
from typing import Any, Dict, List, Optional

from app.config import Settings, get_settings
from app.llm_client import LLMClient
from app.tools import CATERER_RATES, TOOL_SCHEMAS, execute_tool, get_caterer_rate, read_guest_list


SYSTEM_PROMPT = """You are a wedding catering planner agent.
Your job is to calculate the total catering cost in integer rupees and check if it is within the given budget.

You have 3 tools:
1. read_guest_list() -> returns total_guests, veg, non_veg
2. get_caterer_rate(caterer_name) -> returns veg_rate, non_veg_rate in integer rupees
3. calculator(expression) -> evaluates an arithmetic expression and returns integer result

Respond ONLY with valid JSON in one of two formats:
To call a tool:
{"thought": "...", "action": "tool_call", "tool_name": "...", "tool_args": {...}}

To finish:
{"thought": "...", "action": "final_answer", "total_cost": 123456, "within_budget": true, "summary": "..."}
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


def check_success(actual_cost: Optional[int], expected_cost: Optional[int], budget: int) -> bool:
    """Code-based success check: exact integer cost match and within budget."""
    if actual_cost is None or expected_cost is None:
        return False
    return int(actual_cost) == int(expected_cost) and int(actual_cost) <= int(budget)


def run_catering_agent(
    task: str,
    budget: int,
    caterer_name: Optional[str] = None,
    fault_step: Optional[int] = None,
    no_cache: bool = False,
    llm_client: Optional[LLMClient] = None,
    settings: Optional[Settings] = None,
) -> Dict[str, Any]:
    """Run the wedding catering planner agent (max 6 steps)."""
    cfg = settings or get_settings()
    client = llm_client or LLMClient(settings=cfg)

    resolved_caterer = caterer_name or _infer_caterer_from_task(task)
    expected_cost = compute_expected_cost(resolved_caterer) if resolved_caterer else None

    messages: List[Dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Task: {task}\nBudget: {int(budget)} INR"},
    ]

    steps: List[Dict[str, Any]] = []
    actual_cost: Optional[int] = None
    final_output: str = ""
    status = "failed"

    for step_index in range(1, cfg.max_steps + 1):
        llm_input = list(messages)
        decision = client.chat(messages=llm_input, tools=TOOL_SCHEMAS, no_cache=no_cache)
        action = decision.get("action")

        if action == "final_answer":
            actual_cost = int(decision["total_cost"]) if "total_cost" in decision else None
            final_output = str(decision.get("summary", ""))
            status = "completed"
            state_snapshot = {
                "step_index": step_index,
                "messages": list(messages),
                "budget": int(budget),
                "actual_cost": actual_cost,
                "status": status,
            }
            steps.append(
                {
                    "step_index": step_index,
                    "llm_input": llm_input,
                    "llm_output": decision,
                    "tool_name": None,
                    "tool_args": None,
                    "tool_result": None,
                    "injected_fault": False,
                    "state": state_snapshot,
                }
            )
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
        )

        messages.append({"role": "assistant", "content": json.dumps(decision)})
        messages.append({"role": "user", "content": f"Tool {tool_name} result: {json.dumps(tool_result)}"})

        state_snapshot = {
            "step_index": step_index,
            "messages": list(messages),
            "budget": int(budget),
            "actual_cost": actual_cost,
            "status": "running",
        }
        steps.append(
            {
                "step_index": step_index,
                "llm_input": llm_input,
                "llm_output": decision,
                "tool_name": tool_name,
                "tool_args": tool_args,
                "tool_result": tool_result,
                "injected_fault": inject_fault,
                "state": state_snapshot,
            }
        )

    success = check_success(actual_cost, expected_cost, int(budget))
    return {
        "task": task,
        "budget": int(budget),
        "expected_cost": int(expected_cost) if expected_cost is not None else None,
        "actual_cost": actual_cost,
        "success": success,
        "fault_step": fault_step,
        "status": status,
        "final_output": final_output,
        "steps": steps,
    }
