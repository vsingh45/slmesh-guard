"""The Today page: computed from stored events, no model involved."""
from __future__ import annotations


def test_today_points_at_what_needs_a_decision(make, upstream):
    client, store, tid = make(upstream)
    empty = client.get("/v1/today").json()
    assert empty["checks_24h"] == 0 and empty["needs_decision"]["holds"] == 0 and empty["notes"] == []
    for i in range(4):
        store.add_event(tenant_id=tid, request_id=f"r{i}", agent="support-bot", stage="tool_output", action="redact",
                        top_check="prompt_injection", node="cheap", probability=0.95, latency_ms=5, model_version="m1",
                        excerpt="x", reasons=["prompt_injection → redact"])
    store.add_proposal(tid, "incident", "t", "s", {}, "k1")
    t = client.get("/v1/today").json()
    assert t["checks_24h"] == 4 and t["acted_24h"] == 4 and t["needs_decision"]["proposals"] == 1
    assert any("support-bot" in n["text"] for n in t["notes"])
