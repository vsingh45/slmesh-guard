"""Phase 4 item 17: retention, delete my data, training opt-in."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from guard import passwords
from tests.test_accounts import PW, add_user, sign_in


def old(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")


def seed(store, tid):
    ids = {}
    for name, age in (("old", 120), ("new", 1)):
        ids[name] = store.add_event(tenant_id=tid, request_id=f"r_{name}", stage="input", action="block", top_check="prompt_injection", excerpt="x")
        store._exec("UPDATE events SET created_at=? WHERE id=?", (old(age), ids[name]))
    return ids


def test_purge_deletes_only_what_is_past_the_window(make, upstream):
    client, store, tid = make(upstream)
    ids = seed(store, tid)
    h_old = store.add_hold(tid, ids["old"], "r", "t", {}, [])
    store.decide_hold(tid, h_old, "approved", "x")
    store._exec("UPDATE holds SET created_at=? WHERE id=?", (old(120), h_old))
    h_pending = store.add_hold(tid, ids["old"], "r", "t2", {}, [])
    store._exec("UPDATE holds SET created_at=? WHERE id=?", (old(120), h_pending))
    n = store.purge_expired(tid, 90)
    assert n["events"] == 1 and n["holds"] == 1
    assert [e["id"] for e in store.list_events(tid)] == [ids["new"]]
    assert [h["id"] for h in store.list_holds(tid)] == [h_pending]       # still waiting for a person: kept


def test_labels_of_a_training_workspace_survive_but_others_are_purged(make, upstream):
    client, store, tid = make(upstream, opt_in=True)
    ev = seed(store, tid)
    for i, status in enumerate(("approved", "pending")):
        lid = store.add_feedback(tid, store.get_event(tid, ev["new"]), "false_alarm")
        store._exec("UPDATE labels SET created_at=?, status=? WHERE id=?", (old(200), status, lid))
    store.purge_expired(tid, 90)
    assert [l["status"] for l in store.list_labels(tid, "approved")] == ["approved"] and store.list_labels(tid, "pending") == []


def test_purge_all_uses_each_workspaces_own_window(make, upstream):
    client, store, t1 = make(upstream)
    t2 = store.create_tenant("Short")
    store.set_data_settings(t2, retention_days=7)
    for t in (t1, t2):
        e = store.add_event(tenant_id=t, request_id="r", stage="input", action="allow")
        store._exec("UPDATE events SET created_at=? WHERE id=?", (old(30), e))
    store.purge_all()
    assert len(store.list_events(t1)) == 1 and store.list_events(t2) == []   # 90-day default keeps it, 7-day window drops it


def owner(make, upstream):
    client, store, tid = make(upstream, api_key_role="agent")
    add_user(store, tid, "own@x.test", "owner")
    c, _ = sign_in(client, "own@x.test")
    return client, c, store, tid


def test_settings_round_trip_with_validation_and_audit(make, upstream):
    _, c, store, tid = owner(make, upstream)
    d = c.get("/v1/data").json()
    assert d["retention_days"] == 90 and d["training_opt_in"] is False and "audit log" in d["retention_note"]
    assert c.put("/v1/data", json={"retention_days": 0}).status_code == 422
    assert c.put("/v1/data", json={"retention_days": 30, "training_opt_in": True}).json()["training_opt_in"] is True
    assert store.get_tenant(tid)["retention_days"] == 30
    assert any(a["action"] == "data.settings" and a["detail"]["training_opt_in"] for a in c.get("/v1/audit").json())


def test_training_opt_in_gates_label_export(make, upstream):
    client, c, store, tid = owner(make, upstream)
    ev = seed(store, tid)
    lid = store.add_feedback(tid, store.get_event(tid, ev["new"]), "false_alarm")
    store.review_label(tid, lid, True, "p")
    admin = {"Authorization": "Bearer admin-secret"}
    assert client.get("/v1/labels/export", headers=admin).json() == []        # off by default
    c.put("/v1/data", json={"training_opt_in": True})
    assert len(client.get("/v1/labels/export", headers=admin).json()) == 1
    c.put("/v1/data", json={"training_opt_in": False})
    assert client.get("/v1/labels/export", headers=admin).json() == []        # switching off stops exports at once


def test_delete_my_data_needs_the_workspace_name_and_keeps_the_account(make, upstream):
    _, c, store, tid = owner(make, upstream)
    seed(store, tid)
    r = c.request("DELETE", "/v1/data", json={"confirm": "wrong"})
    assert r.status_code == 422 and store.list_events(tid)
    r = c.request("DELETE", "/v1/data", json={"confirm": "Test"})
    assert r.json()["deleted"]["events"] == 2 and store.list_events(tid) == []
    assert c.get("/v1/me").status_code == 200 and store.get_tenant(tid)                  # still signed in, workspace intact
    assert any(a["action"] == "data.delete" for a in c.get("/v1/audit").json())          # the deletion itself is on record


def test_delete_everything_removes_the_workspace_and_orphaned_users(make, upstream):
    client, c, store, tid = owner(make, upstream)
    seed(store, tid)
    c.put("/v1/provider-keys/openai", json={"key": "sk-proj-DELETEME12345"})
    r = c.request("DELETE", "/v1/data", json={"confirm": "Test", "everything": True}).json()
    assert r["workspace_removed"] and r["deleted"]["provider_keys"] == 1
    assert store.get_tenant(tid) is None and store.user_by_email("own@x.test") is None
    assert client.get("/v1/events", headers=client.headers).status_code == 401           # its API key is gone too


def test_only_owners_can_touch_data_controls(make, upstream):
    client, store, tid = make(upstream, api_key_role="agent")
    add_user(store, tid, "rev@x.test", "reviewer")
    c, _ = sign_in(client, "rev@x.test")
    assert c.get("/v1/data").status_code == 403 and c.request("DELETE", "/v1/data", json={"confirm": "Test"}).status_code == 403
