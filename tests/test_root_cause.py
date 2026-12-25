import json
import random

from app.root_cause import (
    baseline_first_step,
    baseline_last_step,
    baseline_random,
    baseline_second_step,
    check_root_cause,
)
from evaluate import split_tasks


class _FakeLLM:
    def __init__(self, reply_total: int) -> None:
        self.reply_total = reply_total
        self.calls = []

    def chat(self, messages, tools=None, no_cache=False):
        self.calls.append({"messages": messages, "tools": tools, "no_cache": no_cache})
        return {"content": json.dumps({"total_cost": self.reply_total})}


def test_tool_mismatch_detected_without_llm() -> None:
    steps = [
        {
            "step_index": 0,
            "tool_name": "read_guest_list",
            "tool_args_json": "{}",
            "tool_result_json": json.dumps({"veg": 999, "non_veg": 1, "total": 1000}),
            "llm_output_json": "{}",
        }
    ]
    res = check_root_cause("Plan catering", 150000, steps, llm_client=None)
    assert res["root_cause_step"] == 0
    assert res["method"] == "tool_mismatch"


def test_llm_recompute_blames_final_step_with_no_cache() -> None:
    steps = [
        {
            "step_index": 0,
            "tool_name": "calculator",
            "tool_args_json": json.dumps({"expression": "100 + 50"}),
            "tool_result_json": json.dumps({"expression": "100 + 50", "result": 150}),
            "llm_output_json": "{}",
        },
        {
            "step_index": 1,
            "tool_name": None,
            "tool_args_json": None,
            "tool_result_json": None,
            "llm_output_json": json.dumps({"total_cost": 999}),
        },
    ]
    llm = _FakeLLM(reply_total=150)
    res = check_root_cause("Plan catering", 1000, steps, llm_client=llm)
    assert res["root_cause_step"] == 1
    assert res["method"] == "llm_recompute"
    assert len(llm.calls) == 1
    assert llm.calls[0]["no_cache"] is True
    assert "999" not in llm.calls[0]["messages"][0]["content"]


def test_returns_unknown_when_no_mismatch() -> None:
    steps = [
        {
            "step_index": 0,
            "tool_name": "calculator",
            "tool_args_json": json.dumps({"expression": "100 + 50"}),
            "tool_result_json": json.dumps({"expression": "100 + 50", "result": 150}),
            "llm_output_json": json.dumps({"total_cost": 150}),
        }
    ]
    llm = _FakeLLM(reply_total=150)
    res = check_root_cause("Plan catering", 1000, steps, llm_client=llm)
    assert res["root_cause_step"] == "unknown"
    assert res["method"] == "unknown"


def test_baselines_and_task_split() -> None:
    steps = [{"step_index": 0}, {"step_index": 1}, {"step_index": 2}]
    assert baseline_first_step(steps) == 0
    assert baseline_second_step(steps) == 1
    assert baseline_last_step(steps) == 2
    assert baseline_random(steps, rng=random.Random(0)) in (0, 1, 2)

    train_t, eval_t = split_tasks(["t1", "t1", "t2", "t3", "t4"], test_ratio=0.5, seed=42)
    assert train_t.isdisjoint(eval_t)
    assert train_t | eval_t == {"t1", "t2", "t3", "t4"}
