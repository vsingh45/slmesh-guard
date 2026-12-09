"""A small tool-calling client for the workspace's own model provider (OpenAI or Anthropic).

Used only by the worker, only for a run a person started, and only with the key that workspace stored.
One neutral message format in, one out, so the runner does not care which provider answers:

    {"role": "user", "content": "..."}
    {"role": "assistant", "text": "...", "tool_calls": [{"id", "name", "args"}]}
    {"role": "tool", "id": "...", "name": "...", "content": "..."}
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

DEFAULT_MODELS = {"anthropic": "claude-haiku-5-5", "openai": "gpt-4o-mini"}


class LLMError(Exception):
    pass


@dataclass
class Turn:
    text: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0


class LLM:
    def __init__(self, provider: str, key: str, model: str | None, base_url: str, client: httpx.AsyncClient | None = None,
                 timeout: float = 60.0) -> None:
        self.provider = provider
        self.model = model or DEFAULT_MODELS[provider]
        self._key, self._base = key, base_url.rstrip("/")
        self._http = client or httpx.AsyncClient()
        self._timeout = timeout

    def __repr__(self) -> str:  # never print the key
        return f"LLM({self.provider}, {self.model})"

    async def step(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]], max_tokens: int = 1200) -> Turn:
        try:
            if self.provider == "anthropic":
                return await self._anthropic(system, messages, tools, max_tokens)
            return await self._openai(system, messages, tools, max_tokens)
        except httpx.HTTPError as e:
            raise LLMError(f"could not reach {self.provider}: {type(e).__name__}") from e

    # ---- OpenAI chat completions -------------------------------------------------------------

    async def _openai(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]], max_tokens: int) -> Turn:
        msgs: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "assistant":
                out: dict[str, Any] = {"role": "assistant", "content": m.get("text") or None}
                if m.get("tool_calls"):
                    out["tool_calls"] = [{"id": c["id"], "type": "function",
                                          "function": {"name": c["name"], "arguments": json.dumps(c["args"])}} for c in m["tool_calls"]]
                msgs.append(out)
            elif m["role"] == "tool":
                msgs.append({"role": "tool", "tool_call_id": m["id"], "content": m["content"]})
            else:
                msgs.append({"role": "user", "content": m["content"]})
        body = {"model": self.model, "messages": msgs, "max_tokens": max_tokens,
                "tools": [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}}
                          for t in tools]}
        r = await self._http.post(f"{self._base}/v1/chat/completions", json=body, timeout=self._timeout,
                                  headers={"authorization": f"Bearer {self._key}"})
        data = self._json(r)
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        calls = []
        for c in msg.get("tool_calls") or []:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            calls.append({"id": c["id"], "name": c["function"]["name"], "args": args if isinstance(args, dict) else {}})
        u = data.get("usage") or {}
        return Turn(msg.get("content") or "", calls, int(u.get("prompt_tokens", 0)), int(u.get("completion_tokens", 0)))

    # ---- Anthropic messages ------------------------------------------------------------------

    async def _anthropic(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]], max_tokens: int) -> Turn:
        msgs: list[dict[str, Any]] = []
        for m in messages:
            if m["role"] == "assistant":
                blocks: list[dict[str, Any]] = ([{"type": "text", "text": m["text"]}] if m.get("text") else [])
                blocks += [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["args"]} for c in m.get("tool_calls", [])]
                msgs.append({"role": "assistant", "content": blocks})
            elif m["role"] == "tool":
                block = {"type": "tool_result", "tool_use_id": m["id"], "content": m["content"]}
                if msgs and msgs[-1]["role"] == "user" and isinstance(msgs[-1]["content"], list):
                    msgs[-1]["content"].append(block)  # several tool results go in one user turn
                else:
                    msgs.append({"role": "user", "content": [block]})
            else:
                msgs.append({"role": "user", "content": m["content"]})
        body = {"model": self.model, "system": system, "messages": msgs, "max_tokens": max_tokens,
                "tools": [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools]}
        r = await self._http.post(f"{self._base}/v1/messages", json=body, timeout=self._timeout,
                                  headers={"x-api-key": self._key, "anthropic-version": "2023-06-01"})
        data = self._json(r)
        text, calls = "", []
        for b in data.get("content") or []:
            if b.get("type") == "text":
                text += b.get("text", "")
            elif b.get("type") == "tool_use":
                calls.append({"id": b["id"], "name": b["name"], "args": b.get("input") or {}})
        u = data.get("usage") or {}
        return Turn(text, calls, int(u.get("input_tokens", 0)), int(u.get("output_tokens", 0)))

    @staticmethod
    def _json(r: httpx.Response) -> dict[str, Any]:
        if r.status_code in (401, 403):
            raise LLMError("the provider rejected the stored key")
        if r.status_code == 429:
            raise LLMError("the provider's rate limit or quota was reached")
        if r.status_code >= 400:
            raise LLMError(f"the provider answered {r.status_code}")
        try:
            return r.json()
        except ValueError as e:
            raise LLMError("the provider sent something that is not JSON") from e
