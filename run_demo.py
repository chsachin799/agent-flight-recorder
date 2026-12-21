import argparse
import json
from app.agent import run_catering_agent


def _print_run(title: str, result: dict) -> None:
    print(f"\n=== {title} ===")
    print(
        f"Status: {result['status']} | Success: {result['success']} | "
        f"Actual: {result['actual_cost']} INR | Expected: {result['expected_cost']} INR | "
        f"Budget: {result['budget']} INR"
    )
    for step in result["steps"]:
        fault_tag = " [FAULT INJECTED]" if step["injected_fault"] else ""
        print(f"Step {step['step_index']}{fault_tag}:")
        print(f"  LLM decision: {json.dumps(step['llm_output'])}")
        if step["tool_name"]:
            print(f"  Tool: {step['tool_name']}({json.dumps(step['tool_args'])}) -> {json.dumps(step['tool_result'])}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run normal and fault-injected catering agent demos.")
    parser.add_argument("--fault-step", type=int, default=2, help="Step index to inject a fault (default: 2)")
    args = parser.parse_args()

    task = "Plan wedding catering with Royal Spice"
    budget = 150000

    normal_run = run_catering_agent(task=task, budget=budget, fault_step=None)
    _print_run("Normal Run", normal_run)

    faulty_run = run_catering_agent(task=task, budget=budget, fault_step=args.fault_step)
    _print_run(f"Fault-Injected Run (fault_step={args.fault_step})", faulty_run)


if __name__ == "__main__":
    main()
