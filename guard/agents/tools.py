"""What the dashboard agent may do. Every tool reads masked data through AgentView; the only write is `propose_rule`,
which creates a pending proposal. Nothing here can change policy, approve, label, or touch keys.
"""
from __future__ import annotations

import json
from typing import Any

from .. import policy_tools
from ..policy import Policy
from .view import AgentView

MAX_RESULT_CHARS = 6000
EXCERPT = 180

SCHEMAS: list[dict[str, Any]] = [
    {"name": "get_stats", "description": "Counts of checks by action, check type, node, plus guard p95 latency, for the last N hours.",
     "parameters": {"type": "object", "properties": {"hours": {"type": "integer", "minimum": 1, "maximum": 720}}, "required": []}},
    {"name": "search_events", "description": "Recent events (masked excerpts only), newest first. All filters optional.",
     "parameters": {"type": "object", "properties": {
         "hours": {"type": "integer", "minimum": 1, "maximum": 720},
         "action": {"type": "string", "enum": ["allow", "log", "redact", "hold", "block"]},
         "check": {"type": "string", "enum": ["prompt_injection", "secrets_pii", "dangerous_tool_call", "exfiltration"]},
         "agent": {"type": "string"}, "tool": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 25}}, "required": []}},
    {"name": "get_request_trace", "description": "All checks of one proxied request, in order.",
     "parameters": {"type": "object", "properties": {"request_id": {"type": "string"}}, "required": ["request_id"]}},
    {"name": "get_event", "description": "One event with its findings and reasons.",
     "parameters": {"type": "object", "properties": {"event_id": {"type": "string"}}, "required": ["event_id"]}},
    {"name": "get_policy", "description": "The workspace's current policy as YAML.", "parameters": {"type": "object", "properties": {}, "required": []}},
    {"name": "list_pending", "description": "What is waiting for a person: held tool calls and open proposals.",
     "parameters": {"type": "object", "properties": {}, "required": []}},
    {"name": "preview_rule", "description": "Dry run: what a plain-English rule would have changed over the last 7 days. Changes nothing. "
     "Example rules: 'block prompt injection in tool output', 'hold refund_order over $200', 'log secrets in user input'.",
     "parameters": {"type": "object", "properties": {"rule": {"type": "string"}}, "required": ["rule"]}},
    {"name": "propose_rule", "description": "Create a PENDING proposal for a person to approve. Always preview_rule first. "
     "This does not change the policy.",
     "parameters": {"type": "object", "properties": {"rule": {"type": "string"}, "title": {"type": "string"}, "why": {"type": "string"}},
                    "required": ["rule", "title", "why"]}},
]


class Toolbox:
    def __init__(self, view: AgentView, tenant_id: str, run_id: str) -> None:
        self.view, self.tid, self.run_id = view, tenant_id, run_id
        self.proposal_ids: list[str] = []
        self.evidence: set[str] = set()

    def call(self, name: str, args: dict[str, Any]) -> str:
        fn = getattr(self, f"_t_{name}", None) if name in {s["name"] for s in SCHEMAS} else None
        if fn is None:
            return json.dumps({"error": f"unknown tool {name}"})
        try:
            out = json.dumps(fn(**args), default=str)
        except (TypeError, ValueError, policy_tools.RuleError) as e:
            out = json.dumps({"error": str(e)[:200]})
        return out if len(out) <= MAX_RESULT_CHARS else out[:MAX_RESULT_CHARS] + '…[truncated]"}'

    # ---- reads ------------------------------------------------------------------------------

    def _row(self, e: dict[str, Any]) -> dict[str, Any]:
        self.evidence.add(e["id"])
        return {"id": e["id"], "request_id": e["request_id"], "time": e["created_at"], "agent": e["agent"], "stage": e["stage"],
                "action": e["action"], "check": e["top_check"], "node": e["decided_by"], "tool": e["tool_name"],
                "excerpt": (e["excerpt"] or "")[:EXCERPT], "reason": (e["reasons"] or [""])[0], "feedback": e.get("feedback")}

    def _t_get_stats(self, hours: int = 24) -> dict[str, Any]:
        return self.view.stats(self.tid, min(max(int(hours), 1), 720))

    def _t_search_events(self, hours: int = 24, action: str | None = None, check: str | None = None, agent: str | None = None,
                         tool: str | None = None, limit: int = 15) -> dict[str, Any]:
        evs = [e for e in self.view.events_since(self.tid, min(max(int(hours), 1), 720), 2000)
               if (not action or e["action"] == action) and (not check or e["top_check"] == check)
               and (not agent or e["agent"] == agent) and (not tool or e["tool_name"] == tool)]
        return {"matched": len(evs), "events": [self._row(e) for e in evs[:min(max(int(limit), 1), 25)]]}

    def _t_get_request_trace(self, request_id: str) -> dict[str, Any]:
        return {"checks": [self._row(e) for e in self.view.request_events(self.tid, request_id)]}

    def _t_get_event(self, event_id: str) -> dict[str, Any]:
        e = self.view.get_event(self.tid, event_id)
        if not e:
            return {"error": "not found"}
        return self._row(e) | {"explanation": e.get("explanation"), "reasons": e["reasons"],
                               "findings": [{"check": f.get("check"), "probability": f.get("probability"), "node": f.get("node")}
                                            for f in (e.get("findings") or [])][:6]}

    def _t_get_policy(self) -> dict[str, Any]:
        return {"yaml": self.view.policy_yaml(self.tid) or policy_tools.policy_to_yaml(self.view.policy(self.tid))}

    def _t_list_pending(self) -> dict[str, Any]:
        return {"holds": [{"id": h["id"], "tool": h["tool_name"], "why": (h["reasons"] or [""])[0], "created_at": h["created_at"]}
                          for h in self.view.list_holds(self.tid)[:15]],
                "proposals": [{"id": p["id"], "kind": p["kind"], "title": p["title"]} for p in self.view.list_proposals(self.tid, "pending")[:15]]}

    # ---- dry run and the single write ---------------------------------------------------------

    def _preview(self, rule: str) -> dict[str, Any]:
        built = policy_tools.apply_rule(self.view.policy_yaml(self.tid), rule)
        cand = Policy.from_yaml(built["yaml"])
        res = policy_tools.preview(self.view.policy(self.tid), cand, self.view.events_since(self.tid, 168, 2000))
        for s in res["samples"]:
            self.evidence.add(s["event_id"])
        return {"rule_means": built["summary"], **res}

    def _t_preview_rule(self, rule: str) -> dict[str, Any]:
        return self._preview(rule)

    def _t_propose_rule(self, rule: str, title: str, why: str) -> dict[str, Any]:
        pv = self._preview(rule)  # also validates the sentence
        title, why = title.strip()[:120] or "Suggested rule", why.strip()[:600]
        pid = self.view.add_proposal(
            self.tid, "agent_rule", title,
            f"{why} Replay over the last 7 days: {pv['changed']} of {pv['events_replayed']} events would change.",
            {"suggested_rule": rule.strip(), "preview": pv, "run_id": self.run_id, "proposed_by": "dashboard-agent",
             "event_ids": sorted(self.evidence)[:20]}, f"agent:{rule.strip().lower()}")
        if pid is None:
            return {"status": "already proposed before (pending, approved or rejected)"}
        self.proposal_ids.append(pid)
        return {"status": "proposed, waiting for a person to approve", "proposal_id": pid}
