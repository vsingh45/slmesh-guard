"""Phase 4 item 13: migrations, Postgres parity, shared Redis rate limiter."""
from __future__ import annotations

import os
import sqlite3
import threading

import pytest
from sqlalchemy import inspect

from guard.auth import RateLimiter
from guard.store import Store

EXPECTED = {"tenants", "api_keys", "events", "holds", "labels", "escalations", "proposals", "jobs", "alembic_version"}


def test_migrations_create_the_schema_and_reopening_is_a_no_op(tmp_path):
    path = str(tmp_path / "g.db")
    s = Store(path)
    assert EXPECTED <= set(inspect(s.engine).get_table_names())
    tid = s.create_tenant("A")
    s.engine.dispose()
    again = Store(path)  # second start: upgrade head does nothing, data stays
    assert again.get_tenant(tid)["name"] == "A"


def test_events_come_back_in_insertion_order_even_within_one_second():
    s = Store(":memory:")
    ids = [s.add_event(tenant_id="t", request_id="r", stage="input", action="allow") for _ in range(5)]
    assert [e["id"] for e in s.request_events("t", "r")] == ids
    assert [e["id"] for e in s.list_events("t")] == ids[::-1]
    assert "seq" not in s.list_events("t")[0]


def test_v02_database_with_indexes_is_carried_over(tmp_path):
    path = str(tmp_path / "v02.db")
    db = sqlite3.connect(path)
    db.executescript("""
      CREATE TABLE tenants (id TEXT PRIMARY KEY, name TEXT NOT NULL, policy_yaml TEXT NOT NULL DEFAULT '', openai_key_env TEXT,
        anthropic_key_env TEXT, training_opt_in INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
      CREATE TABLE events (id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, request_id TEXT NOT NULL, agent TEXT, stage TEXT NOT NULL,
        action TEXT NOT NULL, top_check TEXT, node TEXT, probability REAL, latency_ms INTEGER, model_version TEXT, excerpt TEXT,
        reasons TEXT, explanation TEXT, guard_available INTEGER NOT NULL DEFAULT 1, feedback TEXT, created_at TEXT NOT NULL,
        findings TEXT, escalated INTEGER NOT NULL DEFAULT 0, tool_name TEXT, tool_args TEXT);
      CREATE INDEX events_tenant_time ON events(tenant_id, created_at);
      INSERT INTO tenants VALUES ('ten_1','Old','fail_mode: closed','E1',NULL,1,'2026-12-01T00:00:00+00:00');
      INSERT INTO events (id,tenant_id,request_id,stage,action,created_at) VALUES ('evt_a','ten_1','r','input','block','2026-12-01T00:00:01+00:00');
      INSERT INTO events (id,tenant_id,request_id,stage,action,created_at) VALUES ('evt_b','ten_1','r','input','allow','2026-12-01T00:00:02+00:00');""")
    db.commit(); db.close()
    s = Store(path)
    assert s.get_tenant("ten_1")["policy_yaml"] == "fail_mode: closed" and s.get_tenant("ten_1")["training_opt_in"] == 1
    assert [e["id"] for e in s.request_events("ten_1", "r")] == ["evt_a", "evt_b"]
    assert "legacy_events" not in inspect(s.engine).get_table_names()


def test_two_workers_never_claim_the_same_job(tmp_path):
    s = Store(str(tmp_path / "j.db"))
    for _ in range(20):
        s.add_job("t", "ops_scan")
    got: list[str] = []
    lock = threading.Lock()

    def work():
        while (j := s.claim_job()):
            with lock:
                got.append(j["id"])

    ts = [threading.Thread(target=work) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(got) == 20 and len(set(got)) == 20


# ---- rate limiter ------------------------------------------------------------------------

def test_in_process_limiter_still_works():
    rl = RateLimiter()
    assert [rl.allow("t", 3) for _ in range(5)] == [True, True, True, False, False]


def test_redis_down_falls_back_to_the_local_bucket():
    rl = RateLimiter("redis://127.0.0.1:1")  # nothing listens here
    assert rl.allow("t", 2) and rl.allow("t", 2) and not rl.allow("t", 2)


REDIS = os.environ.get("REDIS_URL") or os.environ.get("TEST_REDIS_URL")


@pytest.mark.skipif(not REDIS, reason="set TEST_REDIS_URL to run against a real Redis")
def test_limit_is_shared_between_two_gateway_replicas():
    import uuid
    tenant = "t_" + uuid.uuid4().hex[:8]
    a, b = RateLimiter(REDIS), RateLimiter(REDIS)
    results = [(a if i % 2 else b).allow(tenant, 6) for i in range(10)]
    assert results.count(True) == 6 and results[:6] == [True] * 6   # one budget across both replicas
