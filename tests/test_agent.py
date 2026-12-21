import json
import sqlite3
from pathlib import Path
from typing import Any, Dict

from app.agent import check_success, run_catering_agent
from app.config import Settings
from app.db import init_db
from app.llm_client import LLMClient
from app.tools import execute_tool


def _mock_transport(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic mock LLM for testing the 4-step catering workflow."""
    messages = payload["messages"]
    last_msg = messages[-1]["content"]

    if "Tool read_guest_list result:" in last_msg:
        return {
            "thought": "Got guest list, now get Royal Spice rates.",
            "action": "tool_call",
            "tool_name": "get_caterer_rate",
            "tool_args": {"caterer_name": "Royal Spice"},
        }
    if "Tool get_caterer_rate result:" in last_msg:
        # Parse guest counts from earlier message and rates from last message
        guest_msg = messages[-3]["content"].split("Tool read_guest_list result: ")[1]
        guests = json.loads(guest_msg)
        rates = json.loads(last_msg.split("Tool get_caterer_rate result: ")[1])
        expr = f"{guests['veg']} * {rates['veg_rate']} + {guests['non_veg']} * {rates['non_veg_rate']}"
        return {
            "thought": "Calculate total catering cost.",
            "action": "tool_call",
            "tool_name": "calculator",
            "tool_args": {"expression": expr},
        }
    if "Tool calculator result:" in last_msg:
        calc = json.loads(last_msg.split("Tool calculator result: ")[1])
        total = int(calc["result"])
        return {
            "thought": "Return final catering cost.",
            "action": "final_answer",
            "total_cost": total,
            "within_budget": total <= 150000,
            "summary": f"Total cost is {total} INR.",
        }
    return {
        "thought": "First read the guest list.",
        "action": "tool_call",
        "tool_name": "read_guest_list",
        "tool_args": {},
    }


def test_normal_run_succeeds(tmp_path: Path) -> None:
    db_path = str(tmp_path / "test.db")
    settings = Settings(db_path=db_path, max_steps=6)
    client = LLMClient(settings=settings, transport_fn=_mock_transport)

    # 120 * 650 + 80 * 850 = 78000 + 68000 = 146000 (computed in code)
    result = run_catering_agent(
        task="Plan catering with Royal Spice",
        budget=150000,
        llm_client=client,
        settings=settings,
    )

    assert result["status"] == "completed"
    assert result["expected_cost"] == 146000
    assert result["actual_cost"] == 146000
    assert result["success"] is True
    assert len(result["steps"]) == 4
    assert all("state" in s for s in result["steps"])


def test_expected_cost_never_in_prompt_or_state(tmp_path: Path) -> None:
    db_path = str(tmp_path / "test_leak.db")
    settings = Settings(db_path=db_path, max_steps=6)
    client = LLMClient(settings=settings, transport_fn=_mock_transport)

    result = run_catering_agent(
        task="Plan catering with Royal Spice",
        budget=150000,
        llm_client=client,
        settings=settings,
    )
    expected_str = str(result["expected_cost"])

    # expected_cost key is never in state or llm_input; value never in llm_input before calculator
    for step in result["steps"][:-1]:
        assert "expected_cost" not in step["state"]
        assert "expected_cost" not in json.dumps(step["llm_input"])
        assert expected_str not in json.dumps(step["llm_input"])


def test_fault_injection_never_cached(tmp_path: Path) -> None:
    db_path = str(tmp_path / "test_fault.db")
    settings = Settings(db_path=db_path, max_steps=6)
    client = LLMClient(settings=settings, transport_fn=_mock_transport)

    # Run with fault injected at step 2 (get_caterer_rate)
    faulty = run_catering_agent(
        task="Plan catering with Royal Spice",
        budget=150000,
        fault_step=2,
        llm_client=client,
        settings=settings,
    )
    assert faulty["success"] is False
    assert faulty["steps"][1]["injected_fault"] is True
    assert faulty["actual_cost"] != 146000

    # Verify response_cache does NOT contain the corrupted veg_rate (950)
    conn = sqlite3.connect(db_path)
    rows = conn.execute("SELECT response_json FROM response_cache WHERE kind = 'tool'").fetchall()
    conn.close()
    for (resp_json,) in rows:
        data = json.loads(resp_json)
        assert data.get("veg_rate") != 950

    # Clean run afterwards should succeed
    clean = run_catering_agent(
        task="Plan catering with Royal Spice",
        budget=150000,
        fault_step=None,
        llm_client=client,
        settings=settings,
    )
    assert clean["success"] is True
    assert clean["actual_cost"] == 146000


def test_no_cache_option(tmp_path: Path) -> None:
    db_path = str(tmp_path / "test_nocache.db")
    init_db(db_path)
    execute_tool("read_guest_list", {}, db_path=db_path, no_cache=True)

    conn = sqlite3.connect(db_path)
    count = conn.execute("SELECT COUNT(*) FROM response_cache").fetchone()[0]
    conn.close()
    assert count == 0


def test_check_success_integer_rupees() -> None:
    assert check_success(146000, 146000, 150000) is True
    assert check_success(155000, 155000, 150000) is False
    assert check_success(140000, 146000, 150000) is False
    assert check_success(None, 146000, 150000) is False


def test_tools_included_for_groq_and_gemini(tmp_path: Path, monkeypatch: Any) -> None:
    captured_requests = []

    class _FakeResp:
        def __init__(self, payload: Dict[str, Any]) -> None:
            self._payload = payload

        def raise_for_status(self) -> None:
            pass

        def json(self) -> Dict[str, Any]:
            return self._payload

    class _FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> "_FakeClient":
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def post(self, url: str, **kwargs: Any) -> _FakeResp:
            captured_requests.append((url, kwargs.get("headers", {}), kwargs["json"]))
            if "groq.com" in url:
                if len(captured_requests) == 1:
                    return _FakeResp({
                        "choices": [{
                            "message": {
                                "content": None,
                                "tool_calls": [{
                                    "function": {"name": "read_guest_list", "arguments": "{}"}
                                }],
                            }
                        }]
                    })
                return _FakeResp({
                    "choices": [{
                        "message": {
                            "content": '{"action": "final_answer", "total_cost": 146000, "summary": "Done"}'
                        }
                    }]
                })
            return _FakeResp({"candidates": [{"content": {"parts": [{"text": '{"action": "final_answer", "total_cost": 1}'}]}}]})

    monkeypatch.setattr("app.llm_client.httpx.Client", _FakeClient)
    tools = [{"name": "read_guest_list", "description": "Read guests", "parameters": {}}]
    msgs = [{"role": "user", "content": "Hi"}]

    groq_client = LLMClient(settings=Settings(llm_provider="groq", llm_api_key="k", db_path=str(tmp_path / "g.db")))
    groq_tool_decision = groq_client.chat(msgs, tools, no_cache=True)
    groq_final_decision = groq_client.chat(msgs, tools, no_cache=True)

    gemini_client = LLMClient(settings=Settings(llm_provider="gemini", llm_api_key="k", db_path=str(tmp_path / "m.db")))
    gemini_client.chat(msgs, tools, no_cache=True)

    groq_body = captured_requests[0][2]
    assert groq_body["tool_choice"] == "auto"
    assert groq_body["parallel_tool_calls"] is False
    assert groq_body["tools"][0]["function"]["name"] == "read_guest_list"
    assert "response_format" not in groq_body
    assert groq_tool_decision["action"] == "tool_call"
    assert groq_tool_decision["tool_name"] == "read_guest_list"
    assert groq_final_decision["action"] == "final_answer"
    assert groq_final_decision["total_cost"] == 146000

    gemini_url, gemini_headers, gemini_body = captured_requests[2]
    assert "key=" not in gemini_url
    assert gemini_headers["x-goog-api-key"] == "k"
    assert "read_guest_list" in gemini_body["contents"][0]["parts"][0]["text"]
