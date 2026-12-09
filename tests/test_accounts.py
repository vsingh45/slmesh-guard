"""Phase 4 item 16: users, login, workspaces, roles, audit log."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from guard import passwords

PW = "correct horse battery"


def add_user(store, tid, email, role, pw=PW):
    uid = store.create_user(email, passwords.hash_password(pw))
    store.set_membership(uid, tid, role)
    return uid


def sign_in(app_client, email, pw=PW, workspace=None):
    c = TestClient(app_client.app)   # a fresh browser: no API key header, its own cookie jar
    r = c.post("/v1/auth/login", json={"email": email, "password": pw, "workspace": workspace})
    assert r.status_code == 200, r.text
    c.headers["X-Requested-With"] = "guard-dashboard"
    return c, r.json()


@pytest.fixture
def ws(make, upstream):
    client, store, tid = make(upstream, api_key_role="agent")
    ids = {r: add_user(store, tid, f"{r}@x.test", r) for r in ("owner", "reviewer", "viewer")}
    return client, store, tid, ids


def hold(store, tid):
    e = store.add_event(tenant_id=tid, request_id="r", stage="tool_call", action="hold", tool_name="refund_order")
    return store.add_hold(tid, e, "r", "refund_order", {"amount": 450}, ["over limit"])


# ---- login -----------------------------------------------------------------------------

def test_login_sets_an_httponly_strict_cookie_and_returns_role(ws):
    client, *_ = ws
    c = TestClient(client.app)
    r = c.post("/v1/auth/login", json={"email": "Reviewer@X.test", "password": PW})
    assert r.status_code == 200 and r.json()["role"] == "reviewer" and r.json()["workspace"]["name"] == "Test"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert c.get("/v1/me").json()["user"]["email"] == "reviewer@x.test"


def test_wrong_password_and_unknown_email_look_the_same(ws):
    client, *_ = ws
    c = TestClient(client.app)
    a = c.post("/v1/auth/login", json={"email": "owner@x.test", "password": "nope-nope-nope"})
    b = c.post("/v1/auth/login", json={"email": "ghost@x.test", "password": "nope-nope-nope"})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_login_is_rate_limited_per_email(ws):
    client, *_ = ws
    c = TestClient(client.app)
    codes = [c.post("/v1/auth/login", json={"email": "owner@x.test", "password": "bad-bad-bad-bad"}).status_code for _ in range(12)]
    assert codes[:10] == [401] * 10 and codes[10:] == [429, 429]
    assert c.post("/v1/auth/login", json={"email": "owner@x.test", "password": PW}).status_code == 429  # even the right one waits


def test_passwords_are_hashed_and_weak_ones_refused(ws):
    client, store, tid, _ = ws
    assert store.user_by_email("owner@x.test")["password_hash"].startswith("$argon2id$") and PW not in store.user_by_email("owner@x.test")["password_hash"]
    owner, _ = sign_in(client, "owner@x.test")
    r = owner.post("/v1/members", json={"email": "new@x.test", "role": "viewer", "password": "short"})
    assert r.status_code == 422 and "10 characters" in r.text


def test_disabled_expired_and_logged_out_sessions_stop_working(ws):
    client, store, tid, _ = ws
    c, info = sign_in(client, "viewer@x.test")
    assert c.get("/v1/events").status_code == 200
    assert c.post("/v1/auth/logout").status_code == 200
    assert c.get("/v1/events").status_code == 401
    c2, info = sign_in(client, "viewer@x.test")
    store._exec("UPDATE sessions SET expires_at='2000-01-01T00:00:00+00:00'")
    assert c2.get("/v1/events").status_code == 401


# ---- roles ------------------------------------------------------------------------------

def test_api_key_is_for_agents_only_by_default(ws, upstream):
    client, *_ = ws
    assert client.get("/v1/events").status_code == 403 and "API key" in client.get("/v1/events").text
    assert client.post("/v1/guard/check", json={"stage": "input", "text": "hi"}).status_code == 200   # proxy-side use still works
    assert client.post("/v1/keys").status_code == 403


def test_legacy_mode_lets_keys_manage(make, upstream):
    client, *_ = make(upstream, api_key_role="owner")
    assert client.get("/v1/events").status_code == 200 and client.post("/v1/keys").status_code == 200


MATRIX = [  # (method, path, json, min role)
    ("GET", "/v1/events", None, "viewer"), ("GET", "/v1/stats", None, "viewer"), ("GET", "/v1/policy", None, "viewer"),
    ("GET", "/v1/inbox", None, "viewer"), ("POST", "/v1/ask", {"question": "how many requests?"}, "viewer"),
    ("POST", "/v1/demo/risky-refund", None, "reviewer"), ("POST", "/v1/redteam", None, "reviewer"), ("POST", "/v1/inbox/scan", {}, "reviewer"),
    ("PUT", "/v1/policy", "fail_mode: open\n", "owner"), ("GET", "/v1/keys", None, "owner"), ("POST", "/v1/keys", None, "owner"),
    ("GET", "/v1/provider-keys", None, "owner"), ("GET", "/v1/members", None, "owner"), ("GET", "/v1/audit", None, "owner"),
]
RANK = {"viewer": 1, "reviewer": 2, "owner": 3}


@pytest.mark.parametrize("method,path,body,minimum", MATRIX)
@pytest.mark.parametrize("role", ["viewer", "reviewer", "owner"])
def test_role_matrix(ws, method, path, body, minimum, role):
    client, *_ = ws
    c, _ = sign_in(client, f"{role}@x.test")
    kw = {"content": body} if isinstance(body, str) else {"json": body} if body is not None else {}
    r = c.request(method, path, **kw)
    assert (r.status_code == 403) == (RANK[role] < RANK[minimum]), f"{role} {method} {path} -> {r.status_code} {r.text[:80]}"


def test_viewer_cannot_decide_holds_or_labels_reviewer_can(ws):
    client, store, tid, _ = ws
    hid = hold(store, tid)
    v, _ = sign_in(client, "viewer@x.test")
    assert v.post(f"/v1/holds/{hid}/approve").status_code == 403
    r, _ = sign_in(client, "reviewer@x.test")
    assert r.post(f"/v1/holds/{hid}/approve").status_code == 200


def test_applying_a_policy_proposal_needs_an_owner(ws):
    client, store, tid, _ = ws
    pid = store.add_proposal(tid, "attack_pattern", "t", "s", {"suggested_rule": "never allow shell"}, "k")
    rv, _ = sign_in(client, "reviewer@x.test")
    assert rv.post(f"/v1/inbox/{pid}/approve").status_code == 403
    assert rv.post(f"/v1/inbox/{pid}/reject").status_code == 200       # saying no is a reviewer's call
    pid2 = store.add_proposal(tid, "attack_pattern", "t", "s", {"suggested_rule": "never allow shell"}, "k2")
    ow, _ = sign_in(client, "owner@x.test")
    assert ow.post(f"/v1/inbox/{pid2}/approve").status_code == 200


def test_a_demotion_applies_on_the_very_next_call(ws):
    client, store, tid, ids = ws
    c, _ = sign_in(client, "owner@x.test")
    assert c.get("/v1/members").status_code == 200
    store.set_membership(ids["owner"], tid, "viewer")
    assert c.get("/v1/members").status_code == 403 and c.get("/v1/events").status_code == 200


# ---- cookies and CSRF -------------------------------------------------------------------

def test_cookie_requests_that_change_things_need_the_dashboard_header(ws):
    client, store, tid, _ = ws
    c, _ = sign_in(client, "owner@x.test")
    del c.headers["X-Requested-With"]
    assert c.get("/v1/events").status_code == 200                       # reading is fine
    r = c.put("/v1/policy", content="fail_mode: closed\n")
    assert r.status_code == 403 and "X-Requested-With" in r.text        # a cross-site form post can't set this header
    c.headers["X-Requested-With"] = "guard-dashboard"
    assert c.put("/v1/policy", content="fail_mode: closed\n").status_code == 200


def test_bearer_session_tokens_work_for_scripts_without_the_header(ws):
    client, *_ = ws
    _, info = sign_in(client, "owner@x.test")
    s = TestClient(client.app)
    assert s.put("/v1/policy", content="fail_mode: open\n", headers={"Authorization": f"Bearer {info['token']}"}).status_code == 200


# ---- members ----------------------------------------------------------------------------

def test_owner_manages_members_and_the_last_owner_is_protected(ws):
    client, store, tid, ids = ws
    o, _ = sign_in(client, "owner@x.test")
    assert o.post("/v1/members", json={"email": "new@x.test", "role": "reviewer", "password": PW}).status_code == 200
    assert sorted(m["email"] for m in o.get("/v1/members").json()) == ["new@x.test", "owner@x.test", "reviewer@x.test", "viewer@x.test"]
    assert o.patch(f"/v1/members/{ids['owner']}", json={"role": "viewer"}).status_code == 409
    assert o.delete(f"/v1/members/{ids['owner']}").status_code == 409
    assert o.patch(f"/v1/members/{ids['viewer']}", json={"role": "reviewer"}).status_code == 200
    v, _ = sign_in(client, "viewer@x.test")
    assert o.delete(f"/v1/members/{ids['viewer']}").status_code == 200
    assert v.get("/v1/events").status_code == 401                        # removal ends their sessions


def test_changing_a_password_signs_everyone_out(ws):
    client, *_ = ws
    c1, _ = sign_in(client, "reviewer@x.test")
    c2, _ = sign_in(client, "reviewer@x.test")
    assert c1.post("/v1/auth/password", json={"current": "wrong-wrong-wrong", "new": "another long phrase"}).status_code == 401
    assert c1.post("/v1/auth/password", json={"current": PW, "new": "another long phrase"}).status_code == 200
    assert c1.get("/v1/events").status_code == 401 and c2.get("/v1/events").status_code == 401
    sign_in(client, "reviewer@x.test", "another long phrase")


# ---- workspaces ------------------------------------------------------------------------------

def test_one_user_two_workspaces_are_kept_apart(make, upstream):
    c1, store, t1 = make(upstream, api_key_role="agent")
    t2 = store.create_tenant("Second")
    uid = add_user(store, t1, "multi@x.test", "owner")
    store.set_membership(uid, t2, "viewer")
    store.add_event(tenant_id=t2, request_id="r2", stage="input", action="block")
    c, info = sign_in(c1, "multi@x.test", workspace=t1)
    assert info["workspace"]["id"] == t1 and len(info["workspaces"]) == 2
    assert c.get("/v1/events").json() == []
    r = c.post("/v1/auth/switch", json={"workspace": t2})
    assert r.json()["role"] == "viewer" and len(c.get("/v1/events").json()) == 1
    assert c.post("/v1/keys").status_code == 403                          # viewer in the second workspace
    assert c.post("/v1/auth/switch", json={"workspace": "ten_other"}).status_code == 403


# ---- audit log -----------------------------------------------------------------------------------

def test_audit_log_records_who_did_what_and_hold_actor_cannot_be_spoofed(ws):
    client, store, tid, _ = ws
    hid = hold(store, tid)
    r, _ = sign_in(client, "reviewer@x.test")
    r.headers["X-Guard-User"] = "the-ceo"                                 # the old, spoofable header is ignored
    r.post(f"/v1/holds/{hid}/approve")
    o, _ = sign_in(client, "owner@x.test")
    o.put("/v1/policy", content="fail_mode: closed\n")
    o.put("/v1/provider-keys/openai", json={"key": "sk-proj-AUDITSECRET0001"})
    log = o.get("/v1/audit").json()
    acts = {(a["action"], a["actor"]) for a in log}
    assert ("hold.approve", "user:reviewer@x.test") in acts and ("policy.update", "user:owner@x.test") in acts
    assert ("provider_key.set", "user:owner@x.test") in acts and ("auth.login", "user:owner@x.test") in acts
    assert store.get_hold(tid, hid)["decided_by"] == "user:reviewer@x.test"
    assert "AUDITSECRET" not in str(log)
    assert o.get("/v1/audit?action=hold").json()[0]["action"] == "hold.approve"


def test_audit_log_is_per_workspace_and_owner_only(ws, make, upstream):
    client, *_ = ws
    other, ostore, otid = make(upstream, api_key_role="agent")
    add_user(ostore, otid, "o2@y.test", "owner")
    oc, _ = sign_in(other, "o2@y.test")
    oc.post("/v1/keys")
    o, _ = sign_in(client, "owner@x.test")
    assert all(a["action"] != "key.create" for a in o.get("/v1/audit").json())
    rv, _ = sign_in(client, "reviewer@x.test")
    assert rv.get("/v1/audit").status_code == 403


def test_admin_creates_a_workspace_with_an_owner(make, upstream):
    client, *_ = make(upstream)
    r = client.post("/admin/tenants", json={"name": "New Co", "owner_email": "boss@new.test", "owner_password": PW},
                    headers={"Authorization": "Bearer admin-secret"})
    assert r.status_code == 200
    c, info = sign_in(client, "boss@new.test")
    assert info["role"] == "owner" and info["workspace"]["name"] == "New Co"
    bad = client.post("/admin/tenants", json={"name": "X", "owner_email": "a@b.test", "owner_password": "weak"},
                      headers={"Authorization": "Bearer admin-secret"})
    assert bad.status_code == 422
