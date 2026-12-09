"""Phase 4 item 14: live token streaming with a holdback buffer and per-sentence checks."""
from __future__ import annotations

import json

import httpx
import pytest

from guard.models import CheckResult, Finding
from guard.streaming import TextGate


def oa(delta: dict, finish=None) -> str:
    return "data: " + json.dumps({"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": "m",
                                  "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}) + "\n\n"


def oa_text(*parts: str) -> list[str]:
    return [oa({"role": "assistant"})] + [oa({"content": p}) for p in parts] + [oa({}, "stop"), "data: [DONE]\n\n"]


def parse_oa(raw: str):
    chunks = [json.loads(b[6:]) for b in raw.split("\n\n") if b.startswith("data: ") and b != "data: [DONE]"]
    text = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks if c.get("choices"))
    return chunks, text


def post(client, upstream, sse, **extra):
    upstream.sse = sse
    return client.post("/v1/chat/completions", json={"model": "m", "stream": True, "messages": [{"role": "user", "content": "hi"}], **extra})


SECRET = "sk-live-ABCDEFGH12345678"


def test_clean_answer_streams_in_pieces_and_is_unchanged(make, upstream):
    client, store, tid = make(upstream)
    r = post(client, upstream, oa_text("Your order ", "ships tomorrow. ", "It should arrive ", "on Friday."))
    chunks, text = parse_oa(r.text)
    assert text == "Your order ships tomorrow. It should arrive on Friday."
    assert sum(1 for c in chunks if c["choices"][0]["delta"].get("content")) >= 2  # more than one piece: it really streams
    assert r.text.rstrip().endswith("data: [DONE]") and upstream.calls[0]["body"]["stream"] is True
    outs = [e for e in store.list_events(tid) if e["stage"] == "output"]
    assert len(outs) == 1  # clean sentences are not logged one by one; the whole answer is logged once


def test_secret_split_across_network_chunks_never_reaches_the_agent(make, upstream):
    client, store, tid = make(upstream)
    r = post(client, upstream, oa_text("Use the key sk-li", "ve-ABCDEFGH1", "2345678 to log in. ", "Then rest."))
    _, text = parse_oa(r.text)
    assert SECRET not in text and "ABCDEFGH" not in text and "Then rest." in text
    assert any(e["action"] == "redact" and e["stage"] == "output" for e in store.list_events(tid))


def test_long_sentence_without_punctuation_is_released_in_pieces_but_secret_still_caught(make, upstream):
    client, _, _ = make(upstream)
    words = "word " * 80
    r = post(client, upstream, oa_text(words[:100], words[100:] + "then " + SECRET[:9], SECRET[9:] + " end"))
    chunks, text = parse_oa(r.text)
    assert SECRET not in text and "ABCDEFGH" not in text
    assert sum(1 for c in chunks if c["choices"][0]["delta"].get("content")) >= 2  # text left before the sentence ended, the held-back tail left at the end


def test_holdback_keeps_the_tail_of_an_open_sentence():
    import asyncio
    from guard.pipeline import Guard, RequestContext
    from guard.policy import Policy
    from guard.slmesh_client import LocalRulesBackend
    from guard.store import Store

    async def go():
        g = TextGate(Guard(LocalRulesBackend(), Store(":memory:")), RequestContext("t", "r", Policy()))
        out = await g.feed("word " * 60)          # 300 chars, no sentence end
        return g, out
    g, out = asyncio.run(go())
    assert out and len(g.buf) >= 40 and "".join(out) + g.buf == "word " * 60


def test_tool_calls_are_buffered_whole_and_checked(make, upstream):
    client, _, _ = make(upstream)
    sse = [oa({"role": "assistant"}),
           oa({"tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": {"name": "lookup_", "arguments": ""}}]}),
           oa({"tool_calls": [{"index": 0, "function": {"name": "order", "arguments": "{\"order_"}}]}),
           oa({"tool_calls": [{"index": 0, "function": {"arguments": "id\": \"1001\"}"}}]}),
           oa({}, "tool_calls"), "data: [DONE]\n\n"]
    chunks, _ = parse_oa(post(client, upstream, sse).text)
    tool_chunks = [c for c in chunks if c["choices"][0]["delta"].get("tool_calls")]
    assert len(tool_chunks) == 1  # one piece, never a half-built call
    fn = tool_chunks[0]["choices"][0]["delta"]["tool_calls"][0]["function"]
    assert fn == {"name": "lookup_order", "arguments": "{\"order_id\": \"1001\"}"}
    assert chunks[-1]["choices"][0]["finish_reason"] == "tool_calls"


def test_dangerous_tool_call_in_a_stream_is_held_and_replaced_by_a_notice(make, upstream):
    client, store, tid = make(upstream)
    sse = [oa({"role": "assistant"}),
           oa({"tool_calls": [{"index": 0, "id": "c", "type": "function", "function": {"name": "delete_files", "arguments": "{\"path\":"}}]}),
           oa({"tool_calls": [{"index": 0, "function": {"arguments": " \"/\"}"}}]}), oa({}, "tool_calls"), "data: [DONE]\n\n"]
    chunks, text = parse_oa(post(client, upstream, sse).text)
    assert not any(c["choices"][0]["delta"].get("tool_calls") for c in chunks)
    assert "held for approval" in text and chunks[-1]["choices"][0]["finish_reason"] == "stop"
    assert store.list_holds(tid)


def test_blocked_sentence_stops_the_stream(make, upstream):
    client, store, tid = make(upstream)
    client.put("/v1/policy", content="actions:\n  output:\n    secrets_pii: block\n")
    r = post(client, upstream, oa_text("Hello there. ", f"The key is {SECRET}. ", "More text that must not arrive. ", "And more."))
    _, text = parse_oa(r.text)
    assert text.startswith("Hello there.") and "blocked by the guard" in text
    assert "must not arrive" not in text and SECRET not in text
    assert r.text.rstrip().endswith("data: [DONE]")


class Split:
    """Flags text only when it contains both words, so each sentence alone looks fine."""
    model_version = "stub"

    async def check(self, req):
        risky = "alpha" in req.text and "beta" in req.text
        return CheckResult(request_id=req.request_id, model_version="stub",
                           findings=[Finding(check="secrets_pii", label="risk" if risky else "safe", probability=0.99, node="cheap")])


def test_a_problem_that_only_shows_across_sentences_is_flagged_after_the_fact(make, upstream):
    client, store, tid = make(upstream, backend=Split())
    client.put("/v1/policy", content="actions:\n  output:\n    secrets_pii: block\n")
    r = post(client, upstream, oa_text("First alpha. ", "Then beta."))
    _, text = parse_oa(r.text)
    assert "First alpha." in text and "flagged after it was sent" in text
    assert any(e["action"] == "block" and e["stage"] == "output" for e in store.list_events(tid))


def test_guard_down_with_fail_closed_blocks_the_stream(make, upstream):
    from guard.slmesh_client import GuardUnavailable

    class Down:
        async def check(self, req):
            raise GuardUnavailable("down")

    client, _, _ = make(upstream, backend=Down())
    client.put("/v1/policy", content="fail_mode: closed\n")
    r = client.post("/v1/chat/completions", json={"model": "m", "stream": True, "messages": [{"role": "user", "content": "hi"}]})
    assert "guard unavailable" in r.text  # request itself is blocked up front, before any provider call
    assert not upstream.calls


def test_provider_error_before_streaming_is_a_normal_http_error(make, upstream):
    client, _, _ = make(upstream)
    upstream.status = 429
    r = post(client, upstream, [])
    assert r.status_code == 429 and "provider says no" in r.text


# ---- Anthropic -----------------------------------------------------------------------------

def an(name: str, payload: dict) -> str:
    return f"event: {name}\ndata: {json.dumps({'type': name, **payload})}\n\n"


def an_stream(blocks: list[tuple[str, dict]], stop="end_turn") -> list[str]:
    out = [an("message_start", {"message": {"id": "m1", "type": "message", "role": "assistant", "model": "m", "content": [], "stop_reason": None}})]
    for i, (kind, spec) in enumerate(blocks):
        if kind == "text":
            out += [an("content_block_start", {"index": i, "content_block": {"type": "text", "text": ""}})]
            out += [an("content_block_delta", {"index": i, "delta": {"type": "text_delta", "text": p}}) for p in spec["parts"]]
        else:
            out += [an("content_block_start", {"index": i, "content_block": {"type": "tool_use", "id": "tu1", "name": spec["name"], "input": {}}})]
            out += [an("content_block_delta", {"index": i, "delta": {"type": "input_json_delta", "partial_json": p}}) for p in spec["parts"]]
        out.append(an("content_block_stop", {"index": i}))
    out += [an("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 5}}), an("message_stop", {})]
    return out


def parse_an(raw: str):
    evs = []
    for b in raw.split("\n\n"):
        if b.strip():
            data = [l[5:].strip() for l in b.split("\n") if l.startswith("data:")][0]
            evs.append(json.loads(data))
    return evs


def apost(client, upstream, sse):
    upstream.sse = sse
    return client.post("/v1/messages", json={"model": "m", "max_tokens": 50, "stream": True, "messages": [{"role": "user", "content": "hi"}]},
                       headers={"X-Upstream-Authorization": "Bearer sk-provider-test"})


def test_anthropic_text_stream_redacts_secret_and_keeps_structure(make, upstream):
    client, _, _ = make(upstream)
    evs = parse_an(apost(client, upstream, an_stream([("text", {"parts": ["Key sk-li", "ve-ABCDEFGH12345678 is set. ", "Done."]})])).text)
    types = [e["type"] for e in evs]
    assert types[0] == "message_start" and types[-1] == "message_stop" and "message_delta" in types
    text = "".join(e["delta"]["text"] for e in evs if e["type"] == "content_block_delta")
    assert "ABCDEFGH" not in text and "Done." in text


def test_anthropic_tool_use_buffered_and_dangerous_one_dropped_with_notice(make, upstream):
    client, store, tid = make(upstream)
    blocks = [("text", {"parts": ["Working on it. "]}), ("tool", {"name": "delete_files", "parts": ["{\"path\":", " \"/\"}"]}),
              ("tool", {"name": "lookup_order", "parts": ["{\"order_id\":", " \"7\"}"]})]
    evs = parse_an(apost(client, upstream, an_stream(blocks, stop="tool_use")).text)
    starts = [e for e in evs if e["type"] == "content_block_start"]
    tools = [e for e in starts if e["content_block"]["type"] == "tool_use"]
    assert [t["content_block"]["name"] for t in tools] == ["lookup_order"]
    assert sorted(e["index"] for e in starts) == list(range(len(starts)))  # indexes stay 0..n-1 after dropping one
    args = "".join(e["delta"]["partial_json"] for e in evs if e["type"] == "content_block_delta" and e["delta"]["type"] == "input_json_delta")
    assert json.loads(args) == {"order_id": "7"}
    assert "held for approval" in json.dumps(evs) and store.list_holds(tid)
    assert [e for e in evs if e["type"] == "message_delta"][0]["delta"]["stop_reason"] == "tool_use"  # a tool call is still pending


def test_anthropic_only_dangerous_tool_turns_into_end_turn(make, upstream):
    client, _, _ = make(upstream)
    evs = parse_an(apost(client, upstream, an_stream([("tool", {"name": "delete_files", "parts": ["{}"]})], stop="tool_use")).text)
    assert not [e for e in evs if e["type"] == "content_block_start" and e["content_block"]["type"] == "tool_use"]
    assert [e for e in evs if e["type"] == "message_delta"][0]["delta"]["stop_reason"] == "end_turn"
