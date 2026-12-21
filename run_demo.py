import argparse
import json
from app.config import get_settings
from app.recorder import get_run, record_run, replay_run


def _print_run(title: str, result: dict) -> None:
    run_id = result.get("run_id") or result.get("id")
    print(f"\n=== {title} (run_id={run_id}) ===")
    print(
        f"Status: {result['status']} | Success: {bool(result['success'])} | "
        f"Actual: {result['actual_cost']} INR | Expected: {result['expected_cost']} INR | "
        f"Budget: {result['budget']} INR"
    )
    if result.get("parent_run_id"):
        print(
            f"Replayed from: {result['parent_run_id']} at step {result['replayed_from_step']} "
            f"(edited_step={result.get('edited_step')}, edited_field={result.get('edited_field')})"
        )
    for step in result["steps"]:
        fault_tag = " [FAULT INJECTED]" if step["injected_fault"] else ""
        print(f"Step {step['step_index']}{fault_tag}:")
        print(f"  LLM decision: {json.dumps(step['llm_output'])}")
        if step["tool_name"]:
            print(f"  Tool: {step['tool_name']}({json.dumps(step['tool_args'])}) -> {json.dumps(step['tool_result'])}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run and replay catering agent demos.")
    parser.add_argument("--fault-step", type=int, default=2, help="Step index to inject a fault (default: 2)")
    parser.add_argument("--replay", type=str, default=None, help="Existing run_id to replay")
    parser.add_argument("--from-step", type=int, default=2, help="Step index to replay from (default: 2)")
    parser.add_argument("--veg-rate", type=int, default=None, help="Corrected veg_rate in integer rupees")
    args = parser.parse_args()

    cfg = get_settings()

    if args.replay:
        parent = get_run(cfg.db_path, args.replay)
        if parent is None:
            raise SystemExit(f"Run not found: {args.replay}")
        edited_result = None
        edited_field = None
        if args.veg_rate is not None:
            step_n = next(s for s in parent["steps"] if s["step_index"] == args.from_step)
            edited_result = dict(step_n["tool_result"] or {})
            edited_result["veg_rate"] = args.veg_rate
            edited_field = "veg_rate"

        replayed = replay_run(
            db_path=cfg.db_path,
            parent_run_id=args.replay,
            from_step=args.from_step,
            edited_tool_result=edited_result,
            edited_field=edited_field,
        )
        _print_run("Replayed Run", replayed)
        return

    task = "Plan wedding catering with Royal Spice"
    budget = 150000

    normal_run = record_run(task=task, budget=budget, fault_step=None)
    _print_run("Normal Run", normal_run)

    faulty_run = record_run(task=task, budget=budget, fault_step=args.fault_step)
    _print_run(f"Fault-Injected Run (fault_step={args.fault_step})", faulty_run)
    print(f"\nReplay command:\n  python run_demo.py --replay {faulty_run['run_id']} --from-step {args.fault_step} --veg-rate 650")


if __name__ == "__main__":
    main()
