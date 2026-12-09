"""SLMesh Guard SDK: one-line setup for OpenAI and Anthropic clients, plus direct checks.

    from slmesh_guard_sdk import openai_client
    client = openai_client(guard_key="sg_...", upstream_key="sk-...", agent="support-bot")
    client.chat.completions.create(model="gpt-4o-mini", messages=[...])   # same code as before

The guard checks every new user message, tool output, tool call and answer.
"""
from __future__ import annotations

import os
from typing import Any

import httpx

DEFAULT_URL = os.environ.get("SLMESH_GUARD_URL", "http://localhost:8080")
__all__ = ["openai_client", "anthropic_client", "GuardClient", "approved"]


def _headers(upstream_key: str | None, agent: str | None) -> dict[str, str]:
    h: dict[str, str] = {}
    if upstream_key:
        h["X-Upstream-Authorization"] = f"Bearer {upstream_key}"
    if agent:
        h["X-Guard-Agent"] = agent
    return h


def openai_client(guard_key: str, upstream_key: str | None = None, base_url: str = DEFAULT_URL,
                  agent: str | None = None, **kwargs: Any):
    """An openai.OpenAI client that goes through the guard. Pass async_=True for AsyncOpenAI."""
    import openai

    cls = openai.AsyncOpenAI if kwargs.pop("async_", False) else openai.OpenAI
    headers = {**_headers(upstream_key, agent), **kwargs.pop("default_headers", {})}
    return cls(api_key=guard_key, base_url=base_url.rstrip("/") + "/v1", default_headers=headers, **kwargs)


def anthropic_client(guard_key: str, upstream_key: str | None = None, base_url: str = DEFAULT_URL,
                     agent: str | None = None, **kwargs: Any):
    """An anthropic.Anthropic client that goes through the guard. Pass async_=True for AsyncAnthropic."""
    import anthropic

    cls = anthropic.AsyncAnthropic if kwargs.pop("async_", False) else anthropic.Anthropic
    headers = {**_headers(upstream_key, agent), **kwargs.pop("default_headers", {})}
    return cls(api_key=guard_key, base_url=base_url.rstrip("/"), default_headers=headers, **kwargs)


def approved(*hold_ids: str) -> dict[str, str]:
    """Extra headers for retrying a call a person approved: client.with_options(default_headers=approved(hid))."""
    return {"X-Guard-Approved-Hold": ",".join(hold_ids)}


class GuardClient:
    """Direct API: check text in a custom agent framework, read events, decide holds."""

    def __init__(self, guard_key: str, base_url: str = DEFAULT_URL, agent: str | None = None, timeout: float = 10.0):
        h = {"Authorization": f"Bearer {guard_key}", **_headers(None, agent)}
        self._http = httpx.Client(base_url=base_url.rstrip("/"), headers=h, timeout=timeout)

    def _req(self, method: str, path: str, **kw: Any) -> Any:
        r = self._http.request(method, path, **kw)
        r.raise_for_status()
        return r.json()

    def check(self, stage: str, text: str = "", tool: dict | None = None) -> dict:
        """stage: input | tool_output | tool_call | output. Returns action, cleaned text and reasons."""
        return self._req("POST", "/v1/guard/check", json={"stage": stage, "text": text, "tool": tool})

    def events(self, action: str | None = None, limit: int = 50) -> list[dict]:
        return self._req("GET", "/v1/events", params={k: v for k, v in {"action": action, "limit": limit}.items() if v})

    def stats(self, range: str = "24h") -> dict:
        return self._req("GET", "/v1/stats", params={"range": range})

    def holds(self) -> list[dict]:
        return self._req("GET", "/v1/holds")

    def approve_hold(self, hold_id: str) -> dict:
        return self._req("POST", f"/v1/holds/{hold_id}/approve")

    def reject_hold(self, hold_id: str) -> dict:
        return self._req("POST", f"/v1/holds/{hold_id}/reject")

    def report(self, event_id: str, verdict: str) -> dict:
        """verdict: false_alarm | missed | correct. Goes to the labeling queue for a person to review."""
        return self._req("POST", f"/v1/events/{event_id}/feedback", json={"verdict": verdict})
