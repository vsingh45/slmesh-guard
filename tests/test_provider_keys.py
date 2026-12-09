"""Phase 4 item 15: provider keys are stored encrypted, never shown, never logged."""
from __future__ import annotations

import json
import logging

import pytest
from sqlalchemy import text

from guard.crypto import CryptoError, EnvWrapper, KeyVault, NotConfigured, Sealed, generate_master_key

KEY = "sk-proj-SUPERSECRETPROVIDERKEY0042"


def reply():
    return {"id": "c", "object": "chat.completion", "created": 1, "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]}


def call(client):
    # no X-Upstream-Authorization: the gateway has to use the stored key
    client.headers.pop("X-Upstream-Authorization", None)
    return client.post("/v1/chat/completions", json={"model": "m", "messages": [{"role": "user", "content": "hi"}]})


def test_stored_key_is_used_for_the_provider_call(make, upstream):
    client, _, _ = make(upstream)
    upstream.reply = reply()
    assert client.put("/v1/provider-keys/openai", json={"key": KEY}).json() == {"provider": "openai", "stored": True, "last4": "0042"}
    assert call(client).status_code == 200
    assert upstream.calls[0]["headers"]["authorization"] == f"Bearer {KEY}"


def test_header_key_still_wins_and_missing_key_is_a_clear_error(make, upstream):
    client, _, _ = make(upstream)
    upstream.reply = reply()
    r = call(client)
    assert r.status_code == 400 and "store one in Setup" in r.text
    client.put("/v1/provider-keys/openai", json={"key": KEY})
    client.headers["X-Upstream-Authorization"] = "Bearer sk-from-header-1234"
    client.post("/v1/chat/completions", json={"model": "m", "messages": [{"role": "user", "content": "hi"}]})
    assert upstream.calls[-1]["headers"]["authorization"] == "Bearer sk-from-header-1234"


def test_database_never_holds_the_plaintext_and_api_never_returns_it(make, upstream, caplog):
    caplog.set_level(logging.DEBUG)
    client, store, tid = make(upstream)
    upstream.reply = reply()
    put = client.put("/v1/provider-keys/openai", json={"key": KEY})
    listing = client.get("/v1/provider-keys")
    call(client)
    assert KEY not in put.text and KEY not in listing.text and KEY not in caplog.text
    assert listing.json()["keys"][0] == {"provider": "openai", "stored": True, "last4": "0042", "saved_at": listing.json()["keys"][0]["saved_at"]}
    with store.engine.connect() as c:
        for table in ("provider_keys", "events", "tenants", "api_keys", "holds", "labels", "proposals", "jobs"):
            dump = json.dumps([list(map(str, r)) for r in c.execute(text(f"SELECT * FROM {table}"))])
            assert KEY not in dump and "SUPERSECRET" not in dump, table


def test_without_a_master_key_nothing_is_stored(make, upstream):
    client, store, tid = make(upstream, vault=KeyVault(None))
    r = client.put("/v1/provider-keys/openai", json={"key": KEY})
    assert r.status_code == 503 and "GUARD_MASTER_KEY" in r.text
    assert store.list_provider_keys(tid) == [] and client.get("/v1/provider-keys").json()["encryption_configured"] is False


def test_validation_and_delete(make, upstream):
    client, _, _ = make(upstream)
    assert client.put("/v1/provider-keys/openai", json={"key": "short"}).status_code == 422
    assert client.put("/v1/provider-keys/openai", json={"key": "has space in it 1234"}).status_code == 422
    assert client.put("/v1/provider-keys/gemini", json={"key": KEY}).status_code == 422
    client.put("/v1/provider-keys/anthropic", json={"key": KEY})
    assert client.delete("/v1/provider-keys/anthropic").status_code == 200
    assert client.delete("/v1/provider-keys/anthropic").status_code == 404


def test_keys_are_per_workspace(make, upstream):
    c1, _, _ = make(upstream)
    c2, _, _ = make(upstream)
    c1.put("/v1/provider-keys/openai", json={"key": KEY})
    assert [k["stored"] for k in c2.get("/v1/provider-keys").json()["keys"]] == [False, False]


# ---- the crypto itself -----------------------------------------------------------------------

def vault():
    return KeyVault(EnvWrapper(generate_master_key()))


def test_roundtrip_and_each_secret_gets_its_own_data_key():
    v = vault()
    a, b = v.seal(KEY, "t1:openai"), v.seal(KEY, "t1:openai")
    assert KEY not in a.ciphertext and KEY not in a.wrapped_key
    assert a.ciphertext != b.ciphertext and a.wrapped_key != b.wrapped_key
    assert v.open(a, "t1:openai") == KEY


def test_ciphertext_is_bound_to_its_workspace_and_provider():
    v = vault()
    s = v.seal(KEY, "t1:openai")
    with pytest.raises(CryptoError):
        v.open(s, "t2:openai")  # copied into another tenant's row
    with pytest.raises(CryptoError):
        v.open(Sealed(s.ciphertext[:-4] + "AAAA", s.wrapped_key), "t1:openai")  # tampered


def test_wrong_master_key_cannot_open():
    s = vault().seal(KEY, "t:p")
    with pytest.raises(CryptoError):
        vault().open(s, "t:p")


def test_rotation_rewraps_without_touching_the_secret():
    old, new = generate_master_key(), generate_master_key()
    s = KeyVault(EnvWrapper(old)).seal(KEY, "t:p")
    v = KeyVault(EnvWrapper(new, [old]))          # during rotation: new active, old retired
    assert v.open(s, "t:p") == KEY
    s2 = Sealed(s.ciphertext, v.rewrap(s.wrapped_key))
    assert s2.ciphertext == s.ciphertext and s2.wrapped_key != s.wrapped_key
    assert KeyVault(EnvWrapper(new)).open(s2, "t:p") == KEY   # old key no longer needed


def test_bad_master_key_is_reported_not_crashed(monkeypatch):
    monkeypatch.setenv("GUARD_MASTER_KEY", "not-a-key")
    with pytest.raises(CryptoError):
        KeyVault.from_env()
    monkeypatch.delenv("GUARD_MASTER_KEY")
    assert KeyVault.from_env().configured is False
    with pytest.raises(NotConfigured):
        KeyVault.from_env().seal("x", "c")


def test_a_damaged_stored_key_gives_a_clear_error_not_a_leak(make, upstream):
    client, store, tid = make(upstream)
    client.put("/v1/provider-keys/openai", json={"key": KEY})
    row = store.get_provider_key_row(tid, "openai")
    store.put_provider_key(tid, "openai", row["ciphertext"][:-6] + "XXXXXX", row["wrapped_key"], "0042")
    r = call(client)
    assert r.status_code == 500 and "store it again" in r.text and KEY not in r.text
