"""Anthropic messages format: find what to check, apply the decisions."""
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from ..models import Action, Stage, ToolInfo
from ..pipeline import Guard, RequestContext, notice


def _block_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


async def guard_request(guard: Guard, ctx: RequestContext, body: dict) -> tuple[dict, str | None]:
    messages = body.get("messages", [])
    last_assistant = max((i for i, m in enumerate(messages) if m.get("role") == "assistant"), default=-1)
    tool_names = {b.get("id"): b.get("name", "tool") for m in messages if m.get("role") == "assistant"
                  and isinstance(m.get("content"), list) for b in m["content"] if b.get("type") == "tool_use"}
    for msg in messages[: last_assistant + 1]:  # the agent resends its history with the original tool outputs
        if msg.get("role") != "user" or not isinstance(msg.get("content"), list):
            continue
        for block in msg["content"]:
            if block.get("type") == "tool_result":
                sent = guard.recall(ctx, _block_text(block.get("content")))
                if sent is not None:
                    block["content"] = [{"type": "text", "text": sent}]
    for msg in messages[last_assistant + 1:]:
        if msg.get("role") != "user":
            continue
        content = msg.get("content")
        if isinstance(content, str):
            res = await guard.check(ctx, Stage.INPUT, content)
            if res.decision.action == Action.BLOCK:
                return body, notice(res.decision, "message")
            msg["content"] = res.text
            continue
        for block in content or []:
            if block.get("type") == "text" and block.get("text"):
                res = await guard.check(ctx, Stage.INPUT, block["text"])
                if res.decision.action == Action.BLOCK:
                    return body, notice(res.decision, "message")
                block["text"] = res.text
            elif block.get("type") == "tool_result":
                text = _block_text(block.get("content"))
                if not text:
                    continue
                name = tool_names.get(block.get("tool_use_id"), "tool")
                res = await guard.check(ctx, Stage.TOOL_OUTPUT, text)
                new = notice(res.decision, f"output of {name}") if res.decision.action == Action.BLOCK else res.text
                guard.remember(ctx, text, new)
                block["content"] = [{"type": "text", "text": new}]
    return body, None


async def guard_response(guard: Guard, ctx: RequestContext, data: dict) -> dict:
    kept: list[dict] = []
    notes: list[str] = []
    for block in data.get("content", []):
        if block.get("type") == "tool_use":
            res = await guard.check(ctx, Stage.TOOL_CALL, "",
                                    ToolInfo(name=block.get("name", "?"), arguments=block.get("input") or {}))
            if res.decision.action in (Action.BLOCK, Action.HOLD):
                notes.append(notice(res.decision, f"call to {block.get('name')}"))
                continue
        elif block.get("type") == "text" and block.get("text"):
            res = await guard.check(ctx, Stage.OUTPUT, block["text"])
            block["text"] = notice(res.decision, "answer") if res.decision.action == Action.BLOCK else res.text
            if ctx.policy.mask_pii_upstream:
                block["text"] = ctx.vault.unmask(block["text"])
        kept.append(block)
    if notes:
        kept.append({"type": "text", "text": "\n".join(notes)})
        if not any(b.get("type") == "tool_use" for b in kept):
            data["stop_reason"] = "end_turn"
    data["content"] = kept
    return data


def blocked_message(body: dict, text: str, request_id: str) -> dict:
    return {"id": f"msg_{request_id}", "type": "message", "role": "assistant", "model": body.get("model", "guard"),
            "content": [{"type": "text", "text": text}], "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 0, "output_tokens": 0}}


async def as_sse(data: dict) -> AsyncIterator[bytes]:
    def ev(name: str, payload: dict) -> bytes:
        return f"event: {name}\ndata: {json.dumps(payload)}\n\n".encode()

    start = {k: v for k, v in data.items() if k != "content"}
    yield ev("message_start", {"type": "message_start", "message": {**start, "content": [], "stop_reason": None}})
    for i, block in enumerate(data.get("content", [])):
        if block.get("type") == "text":
            yield ev("content_block_start", {"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}})
            yield ev("content_block_delta", {"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": block["text"]}})
        else:
            yield ev("content_block_start", {"type": "content_block_start", "index": i,
                                             "content_block": {**block, "input": {}}})
            yield ev("content_block_delta", {"type": "content_block_delta", "index": i,
                                             "delta": {"type": "input_json_delta", "partial_json": json.dumps(block.get("input", {}))}})
        yield ev("content_block_stop", {"type": "content_block_stop", "index": i})
    yield ev("message_delta", {"type": "message_delta", "delta": {"stop_reason": data.get("stop_reason"), "stop_sequence": None},
                               "usage": {"output_tokens": data.get("usage", {}).get("output_tokens", 0)}})
    yield ev("message_stop", {"type": "message_stop"})


async def guard_stream(guard: Guard, ctx: RequestContext, upstream: Any) -> AsyncIterator[bytes]:
    """Live Anthropic stream. Text blocks go through TextGate; tool_use blocks are buffered and checked whole."""
    from ..streaming import TextGate, sse
    out_index = 0
    mapping: dict[int, int] = {}
    kinds: dict[int, str] = {}
    gates: dict[int, TextGate] = {}
    tools: dict[int, dict[str, Any]] = {}
    notes: list[str] = []
    kept_tool = False

    def ev(name: str, payload: dict) -> bytes:
        return sse(payload, name)

    def text_delta(i: int, text: str) -> bytes:
        return ev("content_block_delta", {"type": "content_block_delta", "index": i, "delta": {"type": "text_delta", "text": text}})

    try:
        async for name, raw in upstream.events():
            try:
                d = json.loads(raw)
            except json.JSONDecodeError:
                continue
            t = d.get("type") or name
            i = d.get("index")
            if t == "content_block_start":
                block = d.get("content_block") or {}
                kinds[i] = block.get("type", "other")
                if kinds[i] == "tool_use":
                    tools[i] = {"block": block, "json": ""}
                    continue
                mapping[i] = out_index
                out_index += 1
                if kinds[i] == "text":
                    gates[i] = TextGate(guard, ctx)
                yield ev(t, {**d, "index": mapping[i]})
            elif t == "content_block_delta":
                delta = d.get("delta") or {}
                if kinds.get(i) == "tool_use":
                    tools[i]["json"] += delta.get("partial_json", "")
                elif kinds.get(i) == "text":
                    gate = gates[i]
                    for text in await gate.feed(delta.get("text", "")):
                        yield text_delta(mapping[i], text)
                    if gate.stopped:
                        yield ev("content_block_stop", {"type": "content_block_stop", "index": mapping[i]})
                        yield ev("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 0}})
                        yield ev("message_stop", {"type": "message_stop"})
                        return
                else:
                    yield ev(t, {**d, "index": mapping.get(i, i)})
            elif t == "content_block_stop":
                if kinds.get(i) == "tool_use":
                    tl = tools[i]
                    try:
                        args = json.loads(tl["json"] or "{}")
                    except json.JSONDecodeError:
                        args = {"_raw": tl["json"]}
                    res = await guard.check(ctx, Stage.TOOL_CALL, "", ToolInfo(name=tl["block"].get("name", "?"), arguments=args))
                    if res.decision.action in (Action.BLOCK, Action.HOLD):
                        notes.append(notice(res.decision, f"call to {tl['block'].get('name')}"))
                        continue
                    kept_tool = True
                    mapping[i] = out_index
                    out_index += 1
                    yield ev("content_block_start", {"type": "content_block_start", "index": mapping[i], "content_block": {**tl["block"], "input": {}}})
                    yield ev("content_block_delta", {"type": "content_block_delta", "index": mapping[i], "delta": {"type": "input_json_delta", "partial_json": tl["json"] or "{}"}})
                    yield ev(t, {"type": t, "index": mapping[i]})
                    continue
                if kinds.get(i) == "text":
                    for text in await gates[i].finish():
                        yield text_delta(mapping[i], text)
                yield ev(t, {**d, "index": mapping.get(i, i)})
            elif t == "message_delta":
                if notes:
                    n = out_index
                    out_index += 1
                    yield ev("content_block_start", {"type": "content_block_start", "index": n, "content_block": {"type": "text", "text": ""}})
                    yield text_delta(n, "\n".join(notes))
                    yield ev("content_block_stop", {"type": "content_block_stop", "index": n})
                    if not kept_tool:
                        d = {**d, "delta": {**d.get("delta", {}), "stop_reason": "end_turn"}}
                yield ev(t, d)
            else:
                yield ev(name or t, d)
    finally:
        await upstream.close()
