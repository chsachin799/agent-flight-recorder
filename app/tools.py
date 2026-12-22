import ast
import json
import operator
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.llm_client import get_cached_response, make_cache_key, set_cached_response

GUEST_LIST_PATH = Path(__file__).resolve().parent.parent / "data" / "guest_list.json"

CATERER_RATES: Dict[str, Dict[str, int]] = {
    "royal spice": {"veg_rate": 650, "non_veg_rate": 850},
    "saffron feast": {"veg_rate": 550, "non_veg_rate": 750},
    "annapurna": {"veg_rate": 500, "non_veg_rate": 700},
}

TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "name": "read_guest_list",
        "description": "Read the wedding guest list and return total, veg, and non_veg guest counts.",
        "parameters": {},
    },
    {
        "name": "get_caterer_rate",
        "description": "Get per-plate rates in integer rupees for a caterer (veg_rate and non_veg_rate).",
        "parameters": {"caterer_name": "string"},
    },
    {
        "name": "calculator",
        "description": "Evaluate an arithmetic expression and return an integer result.",
        "parameters": {"expression": "string"},
    },
]

_SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.USub: operator.neg,
}


def _safe_eval_expr(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _safe_eval_expr(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPS:
        return _SAFE_OPS[type(node.op)](_safe_eval_expr(node.left), _safe_eval_expr(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_OPS:
        return _SAFE_OPS[type(node.op)](_safe_eval_expr(node.operand))
    raise ValueError("Unsupported expression")


def read_guest_list() -> Dict[str, Any]:
    with open(GUEST_LIST_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def get_caterer_rate(caterer_name: str) -> Dict[str, Any]:
    key = caterer_name.strip().lower()
    if key not in CATERER_RATES:
        return {"error": f"Unknown caterer: {caterer_name}"}
    return {"caterer": caterer_name, **CATERER_RATES[key]}


def calculator(expression: str) -> Dict[str, int]:
    tree = ast.parse(expression, mode="eval")
    value = int(round(_safe_eval_expr(tree)))
    return {"expression": expression, "result": value}


def _corrupt_result(tool_name: str, result: Dict[str, Any], fault_type: Optional[str] = None) -> Dict[str, Any]:
    """Inject a wrong value into a tool result for testing failure detection."""
    corrupted = dict(result)
    if tool_name == "read_guest_list":
        if "veg" not in corrupted or "non_veg" not in corrupted:
            return result
        corrupted["veg"] = int(corrupted["veg"]) + 100
        corrupted["total_guests"] = int(corrupted["veg"]) + int(corrupted["non_veg"])
    elif tool_name == "get_caterer_rate":
        if fault_type == "wrong_non_veg_rate":
            if "non_veg_rate" not in corrupted:
                return result
            corrupted["non_veg_rate"] = int(corrupted["non_veg_rate"]) + 300
        else:
            if "veg_rate" not in corrupted:
                return result
            corrupted["veg_rate"] = int(corrupted["veg_rate"]) + 300
    elif tool_name == "calculator":
        if "result" not in corrupted:
            return result
        corrupted["result"] = int(corrupted["result"]) + 50000
    return corrupted


def execute_tool(
    tool_name: str,
    args: Dict[str, Any],
    db_path: str,
    no_cache: bool = False,
    inject_fault: bool = False,
    fault_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute a tool with SQLite caching. Never writes injected faults to cache."""
    cache_key = make_cache_key("tool", {"tool_name": tool_name, "args": args})

    result = None
    if not no_cache:
        result = get_cached_response(db_path, cache_key)

    if result is None:
        if tool_name == "read_guest_list":
            result = read_guest_list()
        elif tool_name == "get_caterer_rate":
            result = get_caterer_rate(args.get("caterer_name", ""))
        elif tool_name == "calculator":
            result = calculator(args.get("expression", "0"))
        else:
            raise ValueError(f"Unknown tool: {tool_name}")

        # Never write injected (faulty) values to response_cache
        if not no_cache and not inject_fault:
            set_cached_response(db_path, cache_key, "tool", result)

    if inject_fault:
        return _corrupt_result(tool_name, result, fault_type=fault_type)

    return result
