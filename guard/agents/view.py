"""The only door agents get to the database: read events, read policy, post proposals."""
from __future__ import annotations

from typing import Any

from ..policy import Policy
from ..store import Store


class AgentView:
    ALLOWED = ("tenant_ids", "policy_yaml", "events_since", "list_requests", "request_events", "list_holds",
               "list_proposals", "add_proposal", "get_event", "list_labels", "stats")

    def __init__(self, store: Store) -> None:
        self._s = store

    def tenant_ids(self) -> list[str]:
        return self._s.tenant_ids()

    def policy(self, tenant_id: str) -> Policy:
        row = self._s.get_tenant(tenant_id)
        return Policy.from_yaml(row["policy_yaml"]) if row and row["policy_yaml"] else Policy()

    def policy_yaml(self, tenant_id: str) -> str:
        row = self._s.get_tenant(tenant_id)
        return (row or {}).get("policy_yaml", "") or ""

    def events_since(self, tenant_id: str, hours: int, limit: int = 5000) -> list[dict[str, Any]]:
        return self._s.events_since(tenant_id, hours, limit)

    def list_requests(self, tenant_id: str, limit: int = 30) -> list[dict[str, Any]]:
        return self._s.list_requests(tenant_id, limit)

    def request_events(self, tenant_id: str, request_id: str) -> list[dict[str, Any]]:
        return self._s.request_events(tenant_id, request_id)

    def get_event(self, tenant_id: str, event_id: str) -> dict[str, Any] | None:
        return self._s.get_event(tenant_id, event_id)

    def stats(self, tenant_id: str, hours: int) -> dict[str, Any]:
        return self._s.stats(tenant_id, hours)

    def list_holds(self, tenant_id: str, status: str = "pending") -> list[dict[str, Any]]:
        return self._s.list_holds(tenant_id, status)

    def list_labels(self, tenant_id: str, status: str = "pending") -> list[dict[str, Any]]:
        return self._s.list_labels(tenant_id, status)

    def list_proposals(self, tenant_id: str, status: str | None = None) -> list[dict[str, Any]]:
        return self._s.list_proposals(tenant_id, status)

    def add_proposal(self, tenant_id: str, kind: str, title: str, summary: str, body: dict[str, Any],
                     dedupe_key: str) -> str | None:
        return self._s.add_proposal(tenant_id, kind, title, summary, body, dedupe_key)
