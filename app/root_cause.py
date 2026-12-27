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


def _rule_based_recompute(task: str, tool_results: List[Dict[str, Any]]) -> Optional[int]:
    """Recompute expected total_cost deterministically from task text and recorded tool results only."""
    t = task.lower()
    if "no caterer specified" in t or "unknown number" in t:
        return None

    guests: Optional[Dict[str, Any]] = None
    rates: Optional[Dict[str, Any]] = None
    for item in tool_results:
        name = item.get("tool_name")
        res = item.get("tool_result")
        if not isinstance(res, dict) or "error" in res:
            continue
        if name == "read_guest_list" and "veg" in res and "non_veg" in res:
            guests = res
        elif name == "get_caterer_rate" and "veg_rate" in res and "non_veg_rate" in res:
            rates = res

    all_veg = ("all-veg" in t) or ("all veg" in t)
    if rates is None:
        return None

    if all_veg:
        if guests is not None:
            veg = int(guests.get("total_guests", int(guests["veg"]) + int(guests["non_veg"])))
        else:
            m_all = re.search(r"for\s+all\s+(\d+)\s+guests", t)
            if not m_all:
                return None
            veg = int(m_all.group(1))
        non_veg = 0
    else:
        if guests is None:
            return None
        veg = int(guests["veg"])
        non_veg = int(guests["non_veg"])

    m_min = re.search(r"minimum\s+(\d+)\s+plates", t)
    if ("minimum" in t and "plate" in t) and not m_min:
        return None
    if m_min:
        min_plates = int(m_min.group(1))
        if (veg + non_veg) < min_plates:
            extra = min_plates - (veg + non_veg)
            m_extra = re.search(r"extra\s+plates\s+as\s+(non_veg|veg)", t)
            if m_extra and m_extra.group(1) == "non_veg":
                non_veg += extra
            else:
                veg += extra

    veg_cost = veg * int(rates["veg_rate"])
    m_svc = re.search(r"(\d+)%\s+service\s+charge\s+on\s+veg\s+plates", t)
    if "service charge" in t and not m_svc:
        return None
    if m_svc:
        svc_pct = int(m_svc.group(1))
        veg_cost = int(round(veg_cost * (100 + svc_pct) / 100))

    cost = veg_cost + non_veg * int(rates["non_veg_rate"])
    total_plates = veg + non_veg

    m_tier = re.search(
        r"tiered\s+discount[^.]*?(\d+)%\s+if\s+(?:more\s+than|total\s+plates\s*>)\s*(\d+)(?:\s+plates)?,\s*or\s+(\d+)%\s+if\s+(?:more\s+than|total\s+plates\s*>)\s*(\d+)(?:\s+plates)?",
        t,
    )
    if "tiered" in t and not m_tier:
        return None
    m_disc = None
    if m_tier:
        tiers = sorted(
            [(int(m_tier.group(2)), int(m_tier.group(1))), (int(m_tier.group(4)), int(m_tier.group(3)))],
            reverse=True,
        )
        for threshold, pct in tiers:
            if total_plates > threshold:
                cost = int(round(cost * (100 - pct) / 100))
                break
    else:
        m_disc = re.search(r"(?:applying|apply)\s+(?:a|an)\s+(\d+)%\s+discount", t)
        if m_disc:
            disc_pct = int(m_disc.group(1))
            cost = int(round(cost * (100 - disc_pct) / 100))

    m_flat = re.search(r"(\d+)\s*inr\s+flat\s+discount", t)
    if "flat discount" in t and not m_flat:
        return None
    if m_flat:
        cost = cost - int(m_flat.group(1))

    if "discount" in t and not (m_tier or m_disc or m_flat):
        return None

    m_gst = re.search(r"(\d+)%\s+gst", t)
    if "gst" in t and not m_gst:
        return None
    if m_gst:
        gst_pct = int(m_gst.group(1))
        cost = int(round(cost * (100 + gst_pct) / 100))

    return cost


def check_root_cause(
    task: str,
    budget: int,
    steps: List[Dict[str, Any]],
    llm_client: Optional[LLMClient] = None,
    mode: str = "llm",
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

    # 2. All tool results match: recompute final amount (rule-based or LLM)
    agent_total = _extract_agent_total(ordered)
    if mode == "rule":
        recomputed = _rule_based_recompute(task, tool_results_for_llm)
        if recomputed is not None and agent_total is not None and recomputed != agent_total:
            final_step = ordered[-1]["step_index"]
            return {
                "root_cause_step": final_step,
                "method": "rule_recompute",
                "reason": f"Rule-recomputed total {recomputed} differs from agent total {agent_total}",
            }
        return {"root_cause_step": "unknown", "method": "unknown", "reason": "no mismatch found"}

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
