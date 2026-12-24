"""OpenAI chat-completions format: find what to check, apply the decisions."""
from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

from ..models import Action, Stage, ToolInfo
from ..pipeline import Guard, RequestContext, notice


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return ""


def _set_text(msg: dict, text: str) -> None:
    if isinstance(msg.get("content"), list):
        others = [p for p in msg["content"] if not (isinstance(p, dict) and p.get("type") == "text")]
        msg["content"] = [{"type": "text", "text": text}] + others
    else:
        msg["content"] = text


def new_messages(messages: list[dict]) -> list[int]:
    """Indexes of messages added since the last assistant turn: what this request adds."""
    last_assistant = max((i for i, m in enumerate(messages) if m.get("role") == "assistant"), default=-1)
    return [i for i in range(last_assistant + 1, len(messages)) if messages[i].get("role") in ("user", "tool")]


async def guard_request(guard: Guard, ctx: RequestContext, body: dict) -> tuple[dict, str | None]:
    """Check new user and tool messages. Returns (body to forward, block notice or None)."""
    messages = body.get("messages", [])
    tool_names = {tc.get("id"): tc.get("function", {}).get("name", "tool")
                  for m in messages if m.get("role") == "assistant" for tc in (m.get("tool_calls") or [])}
    new = new_messages(messages)
    for i, old in enumerate(messages):  # the agent resends its history with the original tool outputs
        if old.get("role") == "tool" and i not in new:
            sent = guard.recall(ctx, _text_of(old.get("content")))
            if sent is not None:
                _set_text(old, sent)
    for i in new:
        msg = messages[i]
        text = _text_of(msg.get("content"))
        if not text:
            continue
        if msg["role"] == "user":
            res = await guard.check(ctx, Stage.INPUT, text)
            if res.decision.action == Action.BLOCK:
                return body, notice(res.decision, "message")
            _set_text(msg, res.text)
        else:
            name = tool_names.get(msg.get("tool_call_id"), "tool")
            res = await guard.check(ctx, Stage.TOOL_OUTPUT, text)
            sent = notice(res.decision, f"output of {name}") if res.decision.action == Action.BLOCK else res.text
            guard.remember(ctx, text, sent)
            _set_text(msg, sent)
    return body, None


async def guard_response(guard: Guard, ctx: RequestContext, data: dict) -> dict:
    """Check tool calls and the answer in a non-streaming response."""
    for choice in data.get("choices", []):
        msg = choice.get("message") or {}
        kept, notes = [], []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function", {})
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {"_raw": fn.get("arguments")}
            res = await guard.check(ctx, Stage.TOOL_CALL, "", ToolInfo(name=fn.get("name", "?"), arguments=args))
            if res.decision.action in (Action.BLOCK, Action.HOLD):
                notes.append(notice(res.decision, f"call to {fn.get('name')}"))
            else:
                kept.append(tc)
        if msg.get("tool_calls") is not None:
            msg["tool_calls"] = kept or None
            if not kept:
                msg.pop("tool_calls", None)
                choice["finish_reason"] = "stop"
        content = msg.get("content")
        if isinstance(content, str) and content:
            res = await guard.check(ctx, Stage.OUTPUT, content)
            msg["content"] = notice(res.decision, "answer") if res.decision.action == Action.BLOCK else res.text
        if notes:
            msg["content"] = ((msg.get("content") or "") + "\n" + "\n".join(notes)).strip()
        if ctx.policy.mask_pii_upstream and isinstance(msg.get("content"), str):
            msg["content"] = ctx.vault.unmask(msg["content"])
            for tc in msg.get("tool_calls") or []:
                tc["function"]["arguments"] = ctx.vault.unmask(tc["function"]["arguments"])
    return data


def blocked_completion(body: dict, text: str, request_id: str) -> dict:
    return {"id": f"chatcmpl-{request_id}", "object": "chat.completion", "created": int(time.time()),
            "model": body.get("model", "guard"),
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}


async def as_sse(data: dict) -> AsyncIterator[bytes]:
    """Replay a checked, complete response as an OpenAI-style stream."""
    base = {"id": data.get("id"), "object": "chat.completion.chunk", "created": data.get("created"),
            "model": data.get("model")}
    for choice in data.get("choices", []):
        msg = choice.get("message", {})
        delta: dict[str, Any] = {"role": "assistant"}
        if msg.get("content"):
            delta["content"] = msg["content"]
        if msg.get("tool_calls"):
            delta["tool_calls"] = [{"index": i, **tc} for i, tc in enumerate(msg["tool_calls"])]
        chunk = {**base, "choices": [{"index": choice.get("index", 0), "delta": delta, "finish_reason": None}]}
        yield f"data: {json.dumps(chunk)}\n\n".encode()
        end = {**base, "choices": [{"index": choice.get("index", 0), "delta": {}, "finish_reason": choice.get("finish_reason")}]}
        yield f"data: {json.dumps(end)}\n\n".encode()
    yield b"data: [DONE]\n\n"


async def guard_stream(guard: Guard, ctx: RequestContext, upstream: Any) -> AsyncIterator[bytes]:
    """Live OpenAI stream: text sentence by sentence through TextGate, tool calls buffered and checked whole."""
    from ..streaming import TextGate, sse
    gates: dict[int, TextGate] = {}
    calls: dict[tuple[int, int], dict[str, Any]] = {}
    base: dict[str, Any] = {}

    def chunk(idx: int, delta: dict, finish: str | None = None) -> bytes:
        return sse({**base, "choices": [{"index": idx, "delta": delta, "finish_reason": finish}]})

    try:
        async for _name, raw in upstream.events():
            if raw.strip() == "[DONE]":
                break
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            base = {k: data.get(k) for k in ("id", "object", "created", "model") if k in data}
            choices = data.get("choices") or []
            if not choices:
                yield sse(data)  # usage-only chunk and the like
                continue
            for ch in choices:
                idx = ch.get("index", 0)
                gate = gates.setdefault(idx, TextGate(guard, ctx))
                delta = ch.get("delta") or {}
                if delta.get("role") and not delta.get("content") and not delta.get("tool_calls"):
                    yield chunk(idx, {"role": delta["role"]})
                for tc in delta.get("tool_calls") or []:
                    c = calls.setdefault((idx, tc.get("index", 0)), {"id": None, "name": "", "args": ""})
                    c["id"] = tc.get("id") or c["id"]
                    fn = tc.get("function") or {}
                    c["name"] += fn.get("name") or ""
                    c["args"] += fn.get("arguments") or ""
                if delta.get("content"):
                    for text in await gate.feed(delta["content"]):
                        yield chunk(idx, {"content": text})
                if gate.stopped:
                    yield chunk(idx, {}, "stop")
                    yield b"data: [DONE]\n\n"
                    return
                if ch.get("finish_reason"):
                    finish = ch["finish_reason"]
                    for text in await gate.finish():
                        yield chunk(idx, {"content": text})
                    kept, notes = [], []
                    for (ci, ti), c in sorted(calls.items()):
                        if ci != idx:
                            continue
                        try:
                            args = json.loads(c["args"] or "{}")
                        except json.JSONDecodeError:
                            args = {"_raw": c["args"]}
                        res = await guard.check(ctx, Stage.TOOL_CALL, "", ToolInfo(name=c["name"] or "?", arguments=args))
                        if res.decision.action in (Action.BLOCK, Action.HOLD):
                            notes.append(notice(res.decision, f"call to {c['name']}"))
                        else:
                            kept.append((ti, c))
                    if kept:
                        yield chunk(idx, {"tool_calls": [{"index": n, "id": c["id"], "type": "function",
                                                           "function": {"name": c["name"], "arguments": c["args"]}}
                                                          for n, (_ti, c) in enumerate(kept)]})
                    if notes:
                        yield chunk(idx, {"content": "\n".join(notes)})
                    if calls and not kept:
                        finish = "stop"
                    yield chunk(idx, {}, finish)
    finally:
        await upstream.close()
    yield b"data: [DONE]\n\n"
