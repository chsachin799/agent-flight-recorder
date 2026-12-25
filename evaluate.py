import argparse
import random
import sqlite3
from collections import defaultdict
from typing import Any, Dict, List, Tuple

from app.config import get_settings
from app.llm_client import LLMClient
from app.root_cause import (
    baseline_first_step,
    baseline_last_step,
    baseline_random,
    baseline_second_step,
    check_root_cause,
)


def split_tasks(tasks: List[str], test_ratio: float = 0.5, seed: int = 42) -> Tuple[set[str], set[str]]:
    """Split unique tasks into train/dev and eval sets (by task, never by run)."""
    unique = sorted(set(tasks))
    rng = random.Random(seed)
    rng.shuffle(unique)
    cut = int(len(unique) * (1 - test_ratio))
    return set(unique[:cut]), set(unique[cut:])


def load_labeled_failures(db_path: str) -> List[Dict[str, Any]]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """
        SELECT r.id AS run_id, r.task, r.budget, r.fault_step,
               fl.true_root_cause_step AS label_step,
               fl.failure_type AS label_type
        FROM runs r
        LEFT JOIN failure_labels fl ON fl.run_id = r.id
        WHERE COALESCE(r.excluded, 0) = 0
          AND (r.status = 'failed' OR COALESCE(r.success, 0) = 0)
          AND (r.fault_step IS NOT NULL OR fl.true_root_cause_step IS NOT NULL)
        """
    ).fetchall()
    result = []
    for r in rows:
        steps = conn.execute(
            """
            SELECT step_index, llm_output_json, tool_name, tool_args_json, tool_result_json
            FROM steps
            WHERE run_id = ?
            ORDER BY step_index
            """,
            (r["run_id"],),
        ).fetchall()
        item = dict(r)
        item["true_root_cause_step"] = r["fault_step"] if r["fault_step"] is not None else r["label_step"]
        item["failure_type"] = r["label_type"] or ("injected_fault" if r["fault_step"] is not None else "natural")
        item["steps"] = [dict(s) for s in steps]
        result.append(item)
    conn.close()
    return result


def evaluate_predictions(records: List[Dict[str, Any]], llm_client: LLMClient) -> Dict[str, Any]:
    rng = random.Random(42)
    stats = {
        "injected": {"correct": 0, "total": 0, "confusion": defaultdict(int)},
        "natural": {"correct": 0, "total": 0, "confusion": defaultdict(int)},
        "by_fault_type": defaultdict(lambda: {"correct": 0, "total": 0}),
        "baselines": {
            "first_step": {"correct": 0, "total": 0},
            "second_step": {"correct": 0, "total": 0},
            "last_step": {"correct": 0, "total": 0},
            "random": {"correct": 0, "total": 0},
        },
    }

    for rec in records:
        kind = "injected" if rec["fault_step"] is not None else "natural"
        true_step = rec["true_root_cause_step"]
        ftype = rec["failure_type"]

        # Input rule: pass only task, budget, and recorded steps
        pred = check_root_cause(rec["task"], rec["budget"], rec["steps"], llm_client=llm_client)
        pred_step = pred["root_cause_step"]

        stats[kind]["total"] += 1
        stats["by_fault_type"][ftype]["total"] += 1
        if pred_step == true_step:
            stats[kind]["correct"] += 1
            stats["by_fault_type"][ftype]["correct"] += 1
            stats[kind]["confusion"]["exact_match"] += 1
        elif pred_step == "unknown":
            stats[kind]["confusion"]["unknown"] += 1
        else:
            stats[kind]["confusion"]["wrong_step"] += 1

        for bname, bfn in [
            ("first_step", baseline_first_step),
            ("second_step", baseline_second_step),
            ("last_step", baseline_last_step),
            ("random", lambda s: baseline_random(s, rng=rng)),
        ]:
            stats["baselines"][bname]["total"] += 1
            if bfn(rec["steps"]) == true_step:
                stats["baselines"][bname]["correct"] += 1

    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate root cause checker against failure_labels.")
    parser.add_argument("--db", type=str, default=None, help="Path to SQLite database")
    parser.add_argument("--split", choices=["all", "eval"], default="all", help="Evaluate all or held-out task split")
    args = parser.parse_args()

    cfg = get_settings()
    db_path = args.db or cfg.db_path
    records = load_labeled_failures(db_path)

    if args.split == "eval":
        _, eval_tasks = split_tasks([r["task"] for r in records])
        records = [r for r in records if r["task"] in eval_tasks]

    llm_client = LLMClient()
    stats = evaluate_predictions(records, llm_client)

    print("True steps: injected runs use runs.fault_step; natural runs use failure_labels\n")
    for kind in ("injected", "natural"):
        c, t = stats[kind]["correct"], stats[kind]["total"]
        acc = (c / t * 100) if t else 0.0
        print(f"{kind.upper()} accuracy: {c}/{t} ({acc:.1f}%) | confusion={dict(stats[kind]['confusion'])}")

    print("\nPer fault_type:")
    for ftype, d in sorted(stats["by_fault_type"].items()):
        acc = (d["correct"] / d["total"] * 100) if d["total"] else 0.0
        print(f"  {ftype}: {d['correct']}/{d['total']} ({acc:.1f}%)")

    print("\nBaselines:")
    for bname, d in stats["baselines"].items():
        acc = (d["correct"] / d["total"] * 100) if d["total"] else 0.0
        print(f"  {bname}: {d['correct']}/{d['total']} ({acc:.1f}%)")


if __name__ == "__main__":
    main()
