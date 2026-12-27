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


def test_evaluate_uses_fault_step_for_injected_and_labels_for_natural(tmp_path) -> None:
    import sqlite3
    from app.db import init_db
    from evaluate import evaluate_predictions, load_labeled_failures

    db_path = str(tmp_path / "eval_test.db")
    init_db(db_path)
    conn = sqlite3.connect(db_path)
    # Injected failed run without failure_labels row
    conn.execute(
        "INSERT INTO runs (id, task, budget, success, fault_step, status, excluded) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("r_inj", "task A", 1000, 0, 1, "failed", 0),
    )
    conn.execute(
        "INSERT INTO steps (run_id, step_index, llm_input_json, llm_output_json, tool_name, tool_args_json, tool_result_json, state_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("r_inj", 1, "{}", "{}", "calculator", json.dumps({"expression": "1+1"}), json.dumps({"expression": "1+1", "result": 99}), "{}"),
    )
    # Natural failed run with failure_labels row
    conn.execute(
        "INSERT INTO runs (id, task, budget, success, fault_step, status, excluded) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("r_nat", "task B", 1000, 0, None, "failed", 0),
    )
    conn.execute(
        "INSERT INTO steps (run_id, step_index, llm_input_json, llm_output_json, tool_name, tool_args_json, tool_result_json, state_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("r_nat", 3, "{}", json.dumps({"total_cost": 500}), None, None, None, "{}"),
    )
    conn.execute(
        "INSERT INTO failure_labels (run_id, failure_source, true_root_cause_step, failure_type, notes) VALUES (?, ?, ?, ?, ?)",
        ("r_nat", "natural", 3, "bad_math", "AI-assisted label, checked from recorded steps"),
    )
    conn.commit()
    conn.close()

    records = load_labeled_failures(db_path)
    assert len(records) == 2
    stats = evaluate_predictions(records, _FakeLLM(reply_total=100))
    assert "label_vs_fault_step" not in stats
    assert stats["injected"]["correct"] == 1
    assert stats["natural"]["correct"] == 1


def test_groq_gemini_and_free_text_numbers_parse_error() -> None:
    class _ShapeLLM:
        def __init__(self, resp):
            self.resp = resp
        def chat(self, messages, tools=None, no_cache=False):
            return self.resp

    steps = [
        {"step_index": 0, "tool_name": "calculator", "tool_args_json": json.dumps({"expression": "100 + 50"}), "tool_result_json": json.dumps({"expression": "100 + 50", "result": 150}), "llm_output_json": "{}"},
        {"step_index": 1, "tool_name": None, "tool_args_json": None, "tool_result_json": None, "llm_output_json": json.dumps({"total_cost": 999})},
    ]

    # Gemini shape: {"total_cost": 150}
    res_gemini = check_root_cause("Plan catering", 1000, steps, llm_client=_ShapeLLM({"total_cost": 150}))
    assert res_gemini["root_cause_step"] == 1
    assert res_gemini["method"] == "llm_recompute"

    # Groq shape: {"thought": "", "action": "final_answer", "summary": "{\"total_cost\": 150}"}
    res_groq = check_root_cause("Plan catering", 1000, steps, llm_client=_ShapeLLM({"thought": "", "action": "final_answer", "summary": json.dumps({"total_cost": 150})}))
    assert res_groq["root_cause_step"] == 1
    assert res_groq["method"] == "llm_recompute"

    # Free-text summary with several numbers (no explicit total_cost) -> parse_error
    res_free = check_root_cause("Plan catering", 1000, steps, llm_client=_ShapeLLM({"thought": "", "action": "final_answer", "summary": "200 guests at 500 = 100000, minus 15% = 85000"}))
    assert res_free["root_cause_step"] == "parse_error"
    assert res_free["method"] == "parse_error"


def test_rule_based_checker_reads_only_task_budget_and_steps() -> None:
    """Rule-based mode must only read task, budget, and recorded steps (never structured fields or labels)."""
    from app.tools import execute_tool

    g_res = execute_tool("read_guest_list", {}, db_path=":memory:", no_cache=True, inject_fault=False)
    c_res = execute_tool("get_caterer_rate", {"caterer_name": "Royal Spice"}, db_path=":memory:", no_cache=True, inject_fault=False)
    steps = [
        {"step_index": 0, "tool_name": "read_guest_list", "tool_args_json": "{}", "tool_result_json": json.dumps(g_res), "llm_output_json": "{}"},
        {"step_index": 1, "tool_name": "get_caterer_rate", "tool_args_json": json.dumps({"caterer_name": "Royal Spice"}), "tool_result_json": json.dumps(c_res), "llm_output_json": "{}"},
        {"step_index": 2, "tool_name": None, "tool_args_json": None, "tool_result_json": None, "llm_output_json": json.dumps({"total_cost": 999999})},
    ]
    res = check_root_cause(
        "Plan catering with Royal Spice for the listed guests, applying a 10% discount on the total.",
        135000,
        steps,
        mode="rule",
    )
    assert res["root_cause_step"] == 2
    assert res["method"] == "rule_recompute"


def test_rule_based_checker_order_and_rounding_and_unknown() -> None:
    """Verify rule order, integer rounding, and unknown fallback on unparseable tasks."""
    from app.tools import execute_tool

    g_res = execute_tool("read_guest_list", {}, db_path=":memory:", no_cache=True, inject_fault=False)
    c_res = execute_tool("get_caterer_rate", {"caterer_name": "Annapurna"}, db_path=":memory:", no_cache=True, inject_fault=False)
    steps = [
        {"step_index": 0, "tool_name": "read_guest_list", "tool_args_json": "{}", "tool_result_json": json.dumps(g_res), "llm_output_json": "{}"},
        {"step_index": 1, "tool_name": "get_caterer_rate", "tool_args_json": json.dumps({"caterer_name": "Annapurna"}), "tool_result_json": json.dumps(c_res), "llm_output_json": "{}"},
        {"step_index": 2, "tool_name": None, "tool_args_json": None, "tool_result_json": None, "llm_output_json": json.dumps({"total_cost": 122199})},
    ]
    # Task 40 rule order: min 230 (extra veg -> 150 veg, 80 non_veg) -> +5% veg svc (78750 + 56000 = 134750) -> 10% tiered discount (121275) -> +5% GST (127339)
    task_40 = (
        "Plan catering with Annapurna for the listed guests; minimum 230 plates required, fill extra plates as veg. "
        "First add a 5% service charge on veg plates only, then apply a tiered discount (5% if more than 150 plates, "
        "or 10% if more than 200 plates; the discount applies to the subtotal including the service charge), then add 5% GST. "
        "Round each step to the nearest integer."
    )
    res_mismatch = check_root_cause(task_40, 130000, steps, mode="rule")
    assert res_mismatch["root_cause_step"] == 2
    assert res_mismatch["method"] == "rule_recompute"

    # Exact match -> unknown (no false alarm)
    steps[-1]["llm_output_json"] = json.dumps({"total_cost": 127339})
    res_ok = check_root_cause(task_40, 130000, steps, mode="rule")
    assert res_ok["root_cause_step"] == "unknown"

    # Unparseable / cannot_be_done task -> unknown
    res_unk = check_root_cause("Plan wedding catering for the listed guests (no caterer specified).", 150000, steps, mode="rule")
    assert res_unk["root_cause_step"] == "unknown"


def test_rule_based_checker_tiered_without_plates_suffix_and_fail_closed() -> None:
    """Verify Task 34 tiered wording ('total plates > 150') and fail-closed on unparsed rules."""
    from app.tools import execute_tool

    g_res = execute_tool("read_guest_list", {}, db_path=":memory:", no_cache=True, inject_fault=False)
    c_res = execute_tool("get_caterer_rate", {"caterer_name": "Royal Spice"}, db_path=":memory:", no_cache=True, inject_fault=False)
    steps = [
        {"step_index": 0, "tool_name": "read_guest_list", "tool_args_json": "{}", "tool_result_json": json.dumps(g_res), "llm_output_json": "{}"},
        {"step_index": 1, "tool_name": "get_caterer_rate", "tool_args_json": json.dumps({"caterer_name": "Royal Spice"}), "tool_result_json": json.dumps(c_res), "llm_output_json": "{}"},
        {"step_index": 2, "tool_name": None, "tool_args_json": None, "tool_result_json": None, "llm_output_json": json.dumps({"total_cost": 143100})},
    ]
    task_34 = (
        "Plan catering with Royal Spice for the listed guests; minimum 220 plates required, fill extra plates as veg. "
        "Apply a tiered discount: 5% if total plates > 150, or 10% if total plates > 200. Round to the nearest integer."
    )
    assert check_root_cause(task_34, 145000, steps, mode="rule")["root_cause_step"] == "unknown"

    # Fail-closed on made-up unparsed rule wordings (even with wrong agent total)
    steps[-1]["llm_output_json"] = json.dumps({"total_cost": 1})
    for made_up in [
        "Plan catering with Royal Spice with a seasonal discount.",
        "Plan catering with Royal Spice with a 5% service charge on all plates.",
        "Plan catering with Royal Spice including applicable GST.",
        "Plan catering with Royal Spice with a minimum order of plates.",
    ]:
        assert check_root_cause(made_up, 150000, steps, mode="rule")["root_cause_step"] == "unknown"


def test_rule_based_checker_all_veg_without_read_guest_list() -> None:
    """All-veg tasks that state 'for all 200 guests' should parse even if read_guest_list was not called."""
    from app.tools import execute_tool

    c_res = execute_tool("get_caterer_rate", {"caterer_name": "Royal Spice"}, db_path=":memory:", no_cache=True, inject_fault=False)
    steps = [
        {"step_index": 0, "tool_name": "get_caterer_rate", "tool_args_json": json.dumps({"caterer_name": "Royal Spice"}), "tool_result_json": json.dumps(c_res), "llm_output_json": "{}"},
        {"step_index": 1, "tool_name": None, "tool_args_json": None, "tool_result_json": None, "llm_output_json": json.dumps({"total_cost": 136500})},
    ]
    task_23 = (
        "Plan an all-veg menu with Royal Spice for all 200 guests, adding 5% GST. "
        "Ignore the guest list's veg and non-veg split. All 200 guests eat the veg menu."
    )
    assert check_root_cause(task_23, 140000, steps, mode="rule")["root_cause_step"] == "unknown"
    steps[-1]["llm_output_json"] = json.dumps({"total_cost": 130000})
    assert check_root_cause(task_23, 140000, steps, mode="rule")["root_cause_step"] == 1
