import json
import random
import re
from typing import Any, Dict, List, Optional, Union

from app.llm_client import LLMClient
from app.tools import execute_tool


def _parse_json_field(val: Any) -> Any:
    if isinstance(val, str):
        try:
            return json.loads(val)
        except Exception:
            return val
    return val


def _extract_agent_total(steps: List[Dict[str, Any]]) -> Optional[int]:
    """Extract the agent's reported total_cost from the final step's llm_output."""
    if not steps:
        return None
    last_step = max(steps, key=lambda s: s["step_index"])
    out = _parse_json_field(last_step.get("llm_output_json") or last_step.get("llm_output"))
    if isinstance(out, dict):
        if "total_cost" in out and out["total_cost"] is not None:
            return int(round(float(out["total_cost"])))
        fa = out.get("final_answer")
        if isinstance(fa, dict) and fa.get("total_cost") is not None:
            return int(round(float(fa["total_cost"])))
        content = out.get("content")
        if isinstance(content, str):
            parsed = _parse_json_field(content)
            if isinstance(parsed, dict) and parsed.get("total_cost") is not None:
                return int(round(float(parsed["total_cost"])))
    return None


def _extract_int_from_text(text: str) -> Optional[int]:
    m = re.search(r'"total_cost"\s*:\s*(-?\d+(?:\.\d+)?)', text)
    if m:
        return int(round(float(m.group(1))))
    nums = re.findall(r'-?\d+(?:\.\d+)?', text)
    if nums:
        return int(round(float(nums[-1])))
    return None


def _extract_total_from_llm_response(resp: Any) -> Optional[int]:
    """Extract recomputed total_cost only from an explicit total_cost field (or JSON in summary/content)."""
    if not isinstance(resp, dict):
        return None
    if resp.get("total_cost") is not None:
        return int(round(float(resp["total_cost"])))
    for key in ("summary", "content"):
        val = resp.get(key)
        if isinstance(val, str) and val.strip():
            parsed = _parse_json_field(val)
            if isinstance(parsed, dict) and parsed.get("total_cost") is not None:
                return int(round(float(parsed["total_cost"])))
    return None


def check_root_cause(
    task: str,
    budget: int,
    steps: List[Dict[str, Any]],
    llm_client: Optional[LLMClient] = None,
) -> Dict[str, Any]:
    """Determine the root cause step using only task, budget, and recorded steps.

    Never accesses fault_step, injected_fault, expected_cost, success, or failure_labels.
    """
    ordered = sorted(steps, key=lambda s: s["step_index"])
    if not ordered:
        return {"root_cause_step": "unknown", "method": "unknown", "reason": "no steps"}

    # 1. Re-execute each recorded tool call deterministically
    tool_results_for_llm: List[Dict[str, Any]] = []
    for step in ordered:
        tool_name = step.get("tool_name")
        if not tool_name:
            continue
        raw_args = step.get("tool_args") if "tool_args" in step else step.get("tool_args_json")
        raw_res = step.get("tool_result") if "tool_result" in step else step.get("tool_result_json")
        tool_args = _parse_json_field(raw_args) or {}
        recorded_res = _parse_json_field(raw_res)

        expected_res = execute_tool(tool_name, tool_args, db_path=":memory:", no_cache=True, inject_fault=False)
        if expected_res != recorded_res:
            return {
                "root_cause_step": step["step_index"],
                "method": "tool_mismatch",
                "reason": f"Tool {tool_name} result mismatch at step {step['step_index']}",
            }
        tool_results_for_llm.append(
            {
                "step_index": step["step_index"],
                "tool_name": tool_name,
                "tool_args": tool_args,
                "tool_result": recorded_res,
            }
        )

    # 2. All tool results match: recompute final amount via one LLM call (no_cache=True)
    agent_total = _extract_agent_total(ordered)
    if llm_client is not None and agent_total is not None:
        prompt = (
            f"Task: {task}\n"
            f"Budget: {budget}\n"
            f"Tool results: {json.dumps(tool_results_for_llm)}\n\n"
            "Recompute the final total cost from the tool results and task rules. "
            'Respond with JSON: {"total_cost": <integer>}.'
        )
        resp = llm_client.chat(
            messages=[{"role": "user", "content": prompt}],
            tools=[],
            no_cache=True,
        )
        recomputed = _extract_total_from_llm_response(resp)
        if recomputed is None:
            return {
                "root_cause_step": "parse_error",
                "method": "parse_error",
                "reason": "Could not parse total_cost from LLM recompute response",
            }
        if recomputed != agent_total:
            final_step = ordered[-1]["step_index"]
            return {
                "root_cause_step": final_step,
                "method": "llm_recompute",
                "reason": f"Recomputed total {recomputed} differs from agent total {agent_total}",
            }

    # 3. Nothing found
    return {"root_cause_step": "unknown", "method": "unknown", "reason": "no mismatch found"}


def baseline_first_step(steps: List[Dict[str, Any]]) -> Union[int, str]:
    ordered = sorted(steps, key=lambda s: s["step_index"])
    return ordered[0]["step_index"] if ordered else "unknown"


def baseline_second_step(steps: List[Dict[str, Any]]) -> Union[int, str]:
    ordered = sorted(steps, key=lambda s: s["step_index"])
    if not ordered:
        return "unknown"
    return ordered[1]["step_index"] if len(ordered) >= 2 else ordered[0]["step_index"]


def baseline_last_step(steps: List[Dict[str, Any]]) -> Union[int, str]:
    ordered = sorted(steps, key=lambda s: s["step_index"])
    return ordered[-1]["step_index"] if ordered else "unknown"


def baseline_random(steps: List[Dict[str, Any]], rng: Optional[random.Random] = None) -> Union[int, str]:
    ordered = sorted(steps, key=lambda s: s["step_index"])
    if not ordered:
        return "unknown"
    picker = rng or random
    return picker.choice(ordered)["step_index"]
