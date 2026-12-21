import hashlib
import json
import time
from typing import Any, Callable, Dict, List, Optional
import httpx

from app.config import Settings, get_settings
from app.db import get_connection, init_db


def make_cache_key(kind: str, payload: Dict[str, Any]) -> str:
    """Create a deterministic SHA-256 cache key from kind and full payload."""
    serialized = json.dumps({"kind": kind, **payload}, sort_keys=True)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def get_cached_response(db_path: str, cache_key: str) -> Optional[Dict[str, Any]]:
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT response_json FROM response_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
        if row is None:
            return None
        return json.loads(row["response_json"])
    finally:
        conn.close()


def set_cached_response(db_path: str, cache_key: str, kind: str, response: Dict[str, Any]) -> None:
    init_db(db_path)
    conn = get_connection(db_path)
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO response_cache (cache_key, kind, response_json)
            VALUES (?, ?, ?)
            """,
            (cache_key, kind, json.dumps(response)),
        )
        conn.commit()
    finally:
        conn.close()


class RateLimitTooLongError(Exception):
    """Raised when HTTP 429 retry-after exceeds the max wait threshold."""

    def __init__(self, retry_after: float, message: str) -> None:
        self.retry_after = retry_after
        self.message = message
        super().__init__(f"Rate limit wait {retry_after}s > 120s: {message}")


class LLMClient:
    """Lightweight Groq/Gemini client with SQLite response caching."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        transport_fn: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
    ):
        self.settings = settings or get_settings()
        self.transport_fn = transport_fn
        self.last_cache_hit: bool = False

    def chat(
        self,
        messages: List[Dict[str, str]],
        tools: List[Dict[str, Any]],
        no_cache: bool = False,
    ) -> Dict[str, Any]:
        """Send chat messages to the configured LLM, using SQLite cache unless no_cache=True."""
        cache_payload = {
            "model": self.settings.llm_model,
            "messages": messages,
            "tools": tools,
            "settings": {
                "provider": self.settings.llm_provider,
                "temperature": self.settings.temperature,
            },
        }
        cache_key = make_cache_key("llm", cache_payload)

        self.last_cache_hit = False
        if not no_cache:
            cached = get_cached_response(self.settings.db_path, cache_key)
            if cached is not None:
                self.last_cache_hit = True
                return cached

        if self.transport_fn is not None:
            response = self.transport_fn(cache_payload)
        elif self.settings.llm_provider == "groq":
            response = self._call_groq(messages, tools)
        elif self.settings.llm_provider == "gemini":
            response = self._call_gemini(messages, tools)
        else:
            raise ValueError(f"Unsupported LLM_PROVIDER: {self.settings.llm_provider}")

        if not no_cache:
            set_cached_response(self.settings.db_path, cache_key, "llm", response)

        return response

    @staticmethod
    def _with_tools_message(messages: List[Dict[str, str]], tools: List[Dict[str, Any]]) -> List[Dict[str, str]]:
        if not tools:
            return messages
        tools_msg = {"role": "system", "content": f"Available tools:\n{json.dumps(tools)}"}
        return [tools_msg, *messages]

    @staticmethod
    def _to_openai_tools(tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        formatted = []
        for t in tools:
            props = {k: {"type": v} for k, v in t.get("parameters", {}).items()}
            formatted.append(
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": {"type": "object", "properties": props},
                    },
                }
            )
        return formatted

    def _call_groq(self, messages: List[Dict[str, str]], tools: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not self.settings.llm_api_key:
            raise ValueError("LLM_API_KEY is not set in .env")
        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        body: Dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": messages,
            "temperature": self.settings.temperature,
        }
        if tools:
            body["tools"] = self._to_openai_tools(tools)
            body["tool_choice"] = "auto"
            body["parallel_tool_calls"] = False

        with httpx.Client(timeout=30.0) as client:
            resp = self._post_with_retry(client, url, headers=headers, json=body)
            message = resp.json()["choices"][0]["message"]

        tool_calls = message.get("tool_calls") or []
        if tool_calls:
            fn = tool_calls[0]["function"]
            raw_args = fn.get("arguments") or "{}"
            return {
                "thought": message.get("content") or "",
                "action": "tool_call",
                "tool_name": fn["name"],
                "tool_args": json.loads(raw_args) if isinstance(raw_args, str) else raw_args,
            }

        content = (message.get("content") or "").strip()
        try:
            parsed = json.loads(content)
            if isinstance(parsed, dict) and "action" in parsed:
                return parsed
        except json.JSONDecodeError:
            pass
        return {"thought": "", "action": "final_answer", "summary": content}

    def _call_gemini(self, messages: List[Dict[str, str]], tools: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not self.settings.llm_api_key:
            raise ValueError("LLM_API_KEY is not set in .env")
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.llm_model}:generateContent"
        )
        headers = {"x-goog-api-key": self.settings.llm_api_key}
        full_messages = self._with_tools_message(messages, tools)
        prompt_text = "\n\n".join(f"{m['role'].upper()}: {m['content']}" for m in full_messages)
        body = {
            "contents": [{"parts": [{"text": prompt_text}]}],
            "generationConfig": {
                "temperature": self.settings.temperature,
                "responseMimeType": "application/json",
            },
        }
        with httpx.Client(timeout=30.0) as client:
            resp = self._post_with_retry(client, url, headers=headers, json=body)
            text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(text)

    @staticmethod
    def _post_with_retry(client: httpx.Client, url: str, max_retries: int = 3, **kwargs: Any) -> httpx.Response:
        for attempt in range(max_retries + 1):
            resp = client.post(url, **kwargs)
            if getattr(resp, "status_code", 200) == 429 and attempt < max_retries:
                retry_after = float(resp.headers.get("retry-after", 2.0))
                err_msg = getattr(resp, "text", "") or ""
                try:
                    err_msg = resp.json().get("error", {}).get("message", err_msg)
                except Exception:
                    pass
                print(f"Rate limited (HTTP 429): retry-after {retry_after}s — {err_msg}")
                if retry_after > 120:
                    raise RateLimitTooLongError(retry_after, err_msg)
                time.sleep(retry_after)
                continue
            resp.raise_for_status()
            return resp
        resp.raise_for_status()
        return resp
