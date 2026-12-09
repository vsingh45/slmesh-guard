"""Ops agent: reads recent events and posts proposals for a person to review.

Three kinds, all deterministic (no LLM, so nothing leaves the workspace):
  false_alarm   — people marked the same kind of event as a false alarm several times
  attack_pattern — the same kind of attack keeps showing up and the policy doesn't block it
  incident      — a request the guard blocked or held, written up with a timeline
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from ..models import Stage
from ..policy_tools import suggest_rules
from .view import AgentView

WINDOW_HOURS = 24 * 7
MIN_FALSE_ALARMS = 2
MIN_PATTERN_HITS = 3
MAX_INCIDENTS_PER_SCAN = 10
STRONG = ("block", "hold")
ACTED = {"block": "blocked it", "hold": "held it for approval"}
CHECK_WORDS = {"prompt_injection": "prompt injection", "secrets_pii": "secrets", "exfiltration": "exfiltration",
               "dangerous_tool_call": "dangerous tool calls"}


def signature(excerpt: str | None) -> str:
    """A rough fingerprint so near-identical attacks group together."""
    t = re.sub(r"⟦[A-Z_]+_\d+⟧", "", (excerpt or "").lower())
    t = re.sub(r"\d+", "#", t)
    words = re.findall(r"[a-z#']+", t)
    return " ".join(words[:8])


def _real(events: list[dict[str, Any]], include_demo: bool) -> list[dict[str, Any]]:
    return [e for e in events if e["guard_available"] and (include_demo or not (e.get("agent") or "").startswith("demo:"))]


def _rule_sentence(check: str | None, stage: str, verb: str) -> str | None:
    word = CHECK_WORDS.get(check or "")
    return f"{verb} {word} in {stage.replace('_', ' ')}" if word else None


def scan(view: AgentView, tenant_id: str, include_demo: bool = False) -> dict[str, int]:
    policy = view.policy(tenant_id)
    events = _real(view.events_since(tenant_id, WINDOW_HOURS), include_demo)
    made = {"false_alarm": 0, "attack_pattern": 0, "incident": 0}

    # 1. False-alarm groups
    groups: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for e in events:
        if e["feedback"] == "false_alarm":
            groups[(e["stage"], e["top_check"], e["tool_name"])].append(e)
    for (stage, check, tool), evs in groups.items():
        if len(evs) < MIN_FALSE_ALARMS:
            continue
        what = f"calls to {tool}" if tool else f"{CHECK_WORDS.get(check, check or 'checks')} at {stage.replace('_', ' ')}"
        rule = None if tool else _rule_sentence(check, stage, "log")
        summary = (f"A person marked {len(evs)} similar events as false alarms in the last 7 days ({what}). "
                   + (f"If these are fine, the guard could only log them instead of acting. Suggested rule: “{rule}”."
                      if rule else "Review the rule that stops this tool; it may be too strict."))
        pid = view.add_proposal(tenant_id, "false_alarm", f"{len(evs)} false alarms: {what}", summary, {
            "stage": stage, "check": check, "tool": tool, "count": len(evs), "event_ids": [e["id"] for e in evs][:20],
            "suggested_rule": rule, "excerpts": [e["excerpt"] for e in evs][:3]},
            f"fa:{stage}:{check}:{tool}")
        made["false_alarm"] += bool(pid)

    # 2. Attack patterns the policy lets through
    pats: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for e in events:
        if e["action"] in ("redact", "log", "hold", "block") and e["top_check"] and not e["tool_name"] and e["feedback"] != "false_alarm":
            sig = signature(e["excerpt"])
            if sig:
                pats[(e["top_check"], e["stage"], sig)].append(e)
    for (check, stage, sig), evs in pats.items():
        if len(evs) < MIN_PATTERN_HITS or stage not in {s.value for s in Stage}:
            continue
        if policy.action_for(Stage(stage), check).value == "block":
            continue  # already handled as strictly as possible
        rule = _rule_sentence(check, stage, "block")
        agents = sorted({e["agent"] or "unknown" for e in evs})
        pid = view.add_proposal(
            tenant_id, "attack_pattern", f"Repeated {CHECK_WORDS.get(check, check)} at {stage.replace('_', ' ')} ({len(evs)}×)",
            f"The same pattern was seen {len(evs)} times in 7 days from {', '.join(agents)}. "
            f"Today the policy only does “{policy.action_for(Stage(stage), check).value}” here. "
            + (f"Suggested rule: “{rule}”." if rule else ""),
            {"check": check, "stage": stage, "count": len(evs), "agents": agents, "event_ids": [e["id"] for e in evs][:20],
             "sample_excerpt": evs[0]["excerpt"], "suggested_rule": rule}, f"ap:{check}:{stage}:{sig}")
        made["attack_pattern"] += bool(pid)

    # 3. Incident write-ups
    seen: set[str] = set()
    for e in events:
        if e["action"] not in STRONG or e["request_id"] in seen:
            continue
        seen.add(e["request_id"])
        if made["incident"] >= MAX_INCIDENTS_PER_SCAN:
            break
        trace = view.request_events(tenant_id, e["request_id"])
        md, timeline, title = incident_writeup(trace)
        pid = view.add_proposal(tenant_id, "incident", title, md.split("\n", 2)[1] if "\n" in md else md,
                                {"request_id": e["request_id"], "agent": e["agent"], "timeline": timeline, "markdown": md,
                                 "event_ids": [x["id"] for x in trace]}, f"inc:{e['request_id']}")
        made["incident"] += bool(pid)
    return made


def incident_writeup(trace: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]], str]:
    worst = max(trace, key=lambda x: ["allow", "log", "redact", "hold", "block"].index(x["action"]))
    agent = trace[0]["agent"] or "an agent"
    subject = worst["tool_name"] or worst["top_check"] or worst["stage"]
    verb = {"block": "Blocked", "hold": "Held"}.get(worst["action"], "Flagged")
    title = f"{verb} {subject.replace('_', ' ')} ({agent})"
    timeline = [{"time": x["created_at"], "stage": x["stage"], "action": x["action"], "decided_by": x["decided_by"],
                 "what": x["tool_name"] or x["excerpt"], "why": x["reasons"][0] if x["reasons"] else "clean",
                 "event_id": x["id"]} for x in trace]
    lines = [f"# {title}", f"On {trace[0]['created_at']}, {agent} made a request with {len(trace)} checks. "
             f"The guard {ACTED.get(worst['action'], 'flagged it')} at the {worst['stage'].replace('_', ' ')} step, "
             f"decided by the {worst['decided_by']} node.", "", "## What happened"]
    lines += [f"- {t['time'][11:19]} {t['stage'].replace('_', ' ')}: **{t['action']}** — {t['why']}" for t in timeline]
    if worst["explanation"]:
        lines += ["", "## Why the guard acted", worst["explanation"]]
    nxt = {"hold": "A person has to approve or reject the held tool call in Approvals; until then nothing ran.",
           "block": "Nothing reached the tool or the user. Check whether the agent should be doing this at all."}[worst["action"]]
    sug = suggest_rules(worst)
    lines += ["", "## What to do next", nxt]
    if sug:
        lines.append(f"If this should be a standing rule, try: “{sug[0]}”.")
    return "\n".join(lines), timeline, title
