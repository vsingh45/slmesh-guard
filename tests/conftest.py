from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from guard.app import create_app
from guard.config import Settings
from guard.crypto import EnvWrapper, KeyVault, generate_master_key
from guard.slmesh_client import LocalRulesBackend
from guard.store import Store

ROOT = Path(__file__).resolve().parents[1]


class FakeUpstream:
    """Records what reached the provider and answers with a scripted reply."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.reply: dict = {}
        self.sse: list[str] | None = None   # raw SSE blocks; when set, the provider answers with a stream
        self.status = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append({"url": str(request.url), "headers": dict(request.headers), "body": json.loads(request.content)})
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "provider says no"}})
        if self.sse is not None and json.loads(request.content).get("stream"):
            return httpx.Response(200, content="".join(self.sse).encode(), headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=self.reply)


@pytest.fixture
def upstream() -> FakeUpstream:
    return FakeUpstream()


def new_store() -> Store:
    """In-memory SQLite by default. With TEST_DATABASE_URL set (CI), the whole suite runs on Postgres instead."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        return Store(":memory:")
    import uuid

    from sqlalchemy import text

    from guard.store import make_engine
    schema = "t_" + uuid.uuid4().hex[:10]  # one schema per store, so tests that use two workspaces stay apart
    eng = make_engine(url)
    with eng.begin() as c:
        c.execute(text(f"CREATE SCHEMA {schema}"))
    eng.dispose()
    return Store(f"{url}{'&' if '?' in url else '?'}options=-csearch_path%3D{schema}")


def make_client(upstream: FakeUpstream, policy_path: str | None = None, backend=None, opt_in: bool = False, vault=None, model_admin: bool = False, **settings):
    store = new_store()
    policy = (ROOT / policy_path).read_text() if policy_path else ""
    tid = store.create_tenant("Test", policy, training_opt_in=opt_in)
    key = store.create_api_key(tid)
    if model_admin:
        settings["model_admin_workspace"] = tid
    app = create_app(Settings(db_path=":memory:", admin_token="admin-secret", **{"api_key_role": "owner", **settings}), backend=backend or LocalRulesBackend(),
                     upstream_client=httpx.AsyncClient(transport=httpx.MockTransport(upstream.handler)), store=store,
                     vault=vault or KeyVault(EnvWrapper(generate_master_key())))
    client = TestClient(app)
    client.headers.update({"Authorization": f"Bearer {key}", "X-Upstream-Authorization": "Bearer sk-provider-test"})
    return client, store, tid


@pytest.fixture
def make():
    return make_client
