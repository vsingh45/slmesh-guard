"""“Ask the guard”: plain-English questions about a workspace's own events.

Templated, not generated: a question is matched to one of a few intents and answered from stored
events (masked excerpts only), with the event ids it used as evidence. Nothing is sent to a model
provider, and Guard has no LLM-backed version: it stays on small models only.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

from .view import AgentView

ACTION_WORDS = {"blocked": "block", "block": "block", "held": "hold", "hold": "hold", "holds": "hold",
                "redacted": "redact", "redact": "redact", "allowed": "allow", "logged": "log"}
CHECK_NAMES = {"prompt_injection": "prompt injection", "secrets_pii": "secrets or personal data",
               "exfiltration": "data exfiltration", "dangerous_tool_call": "dangerous tool calls"}
EXAMPLES = ["How many requests were blocked this week?", "What did the guard catch today?",
            "Which agent triggered the most alerts in the last 7 days?", "What needs my attention?",
            "Why was evt_… held?", "How many false alarms did we mark this month?",
            "How fast is the guard?", "Was the guard unavailable in the last 24 hours?"]


def parse_range(q: str) -> tuple[int, str]:
    m = re.search(r"(\d+)\s*(hour|hr|h|day|d|week|w)s?\b", q)
    if m:
        n, u = int(m.group(1)), m.group(2)
        hours = n * (1 if u in ("hour", "hr", "h") else 24 if u in ("day", "d") else 168)
        return min(hours, 24 * 30), f"the last {n} {'hour' if hours == n else 'day' if u in ('day', 'd') else 'week'}{'s' if n != 1 else ''}"
    if re.search(r"last hour", q):
        return 1, "the last hour"
    if "month" in q:
        return 24 * 30, "the last 30 days"
    if "week" in q:
        return 24 * 7, "the last 7 days"
    if "today" in q or "24" in q:
        return 24, "the last 24 hours"
    return 24, "the last 24 hours (no time given, so I assumed this)"


def _n(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def answer(view: AgentView, tenant_id: str, question: str) -> dict[str, Any]:
    q = question.lower().strip()
    hours, span = parse_range(q)
    out = lambda text, intent, ev=(), **kw: {"question": question, "answer": text, "intent": intent,  # noqa: E731
                                              "evidence": list(ev)[:10], "range": span, "understood": intent != "help", **kw}

    ident = re.search(r"\b(evt_[0-9a-f]+|req_[0-9a-f]+)\b", question)
    if ident and re.search(r"\b(why|what|explain|happen)", q):
        key = ident.group(1)
        evs = [view.get_event(tenant_id, key)] if key.startswith("evt_") else view.request_events(tenant_id, key)
        evs = [e for e in evs if e]
        if not evs:
            return out(f"I couldn't find {key} in this workspace.", "explain")
        lines = []
        for e in evs:
            why = e["reasons"][0] if e["reasons"] else "nothing risky found"
            expl = f" {e['explanation']}" if e["explanation"] else ""
            lines.append(f"At the {e['stage'].replace('_', ' ')} step the guard chose “{e['action']}” ({why}); decided by the "
                         f"{e['decided_by']} node, model {e['model_version']}.{expl}")
        return out("\n".join(lines), "explain", [e["id"] for e in evs])

    if re.search(r"attention|pending|waiting|todo|to do|approve", q):
        holds = view.list_holds(tenant_id, "pending")
        labels = view.list_labels(tenant_id, "pending")
        props = view.list_proposals(tenant_id, "pending")
        bits = [_n(len(holds), "tool call") + " waiting for approval", _n(len(props), "proposal") + " in the Ops inbox",
                _n(len(labels), "label") + " to review"]
        return out("Right now: " + "; ".join(bits) + ".", "attention", [h["event_id"] for h in holds])

    events = view.events_since(tenant_id, hours)
    real = [e for e in events if not (e.get("agent") or "").startswith("demo:")]
    pool = real or events  # demo traffic only when that's all there is
    note = "" if real or not events else " (only demo traffic exists in this range)"

    if re.search(r"false alarm|false positive|wrong", q):
        fa = [e for e in pool if e["feedback"] == "false_alarm"]
        top = Counter(e["top_check"] or e["tool_name"] or "?" for e in fa).most_common(1)
        extra = f" Most were about {top[0][0]}." if top else ""
        return out(f"{_n(len(fa), 'event')} marked as false alarms in {span}.{extra}{note}", "false_alarms", [e["id"] for e in fa])

    if re.search(r"unavailable|down|outage|offline", q):
        bad = [e for e in pool if not e["guard_available"]]
        return out(f"SLMesh was unreachable for {_n(len(bad), 'check')} in {span}; fail_mode decided those." if bad
                   else f"No. SLMesh answered every check in {span}.{note}", "availability", [e["id"] for e in bad])

    if re.search(r"fast|slow|latency|speed|how long|p95", q):
        lat = sorted(e["latency_ms"] or 0 for e in pool if e["guard_available"])
        if not lat:
            return out(f"No checks in {span}.", "latency")
        p = lambda f: lat[min(len(lat) - 1, int(len(lat) * f))]  # noqa: E731
        return out(f"{len(lat)} checks in {span}: median {p(0.5)} ms, 95th percentile {p(0.95)} ms, slowest {lat[-1]} ms.{note}", "latency")

    if re.search(r"\bagent", q) and re.search(r"most|top|which|worst", q):
        flagged = [e for e in pool if e["action"] not in ("allow", "log")]
        c = Counter(e["agent"] or "unnamed" for e in flagged).most_common(3)
        if not c:
            return out(f"No agent triggered an action in {span}.", "agents")
        return out(f"In {span}: " + ", ".join(f"{a} ({_n(n, 'action')})" for a, n in c) + f".{note}", "agents",
                   [e["id"] for e in flagged if (e["agent"] or "unnamed") == c[0][0]])

    if re.search(r"which (node|model)|small model|big model|escalat", q):
        by_node = Counter(e["decided_by"] for e in pool if e["guard_available"])
        esc = sum(e["escalated"] for e in pool)
        return out(f"Decisions by node in {span}: " + (", ".join(f"{k} {v}" for k, v in by_node.most_common()) or "none")
                   + f". {_n(esc, 'check')} went to the big model.{note}", "nodes")

    # counts by action: "how many were blocked", "how many holds"
    act = next((ACTION_WORDS[w] for w in re.findall(r"[a-z]+", q) if w in ACTION_WORDS), None)
    if act and re.search(r"how many|count|number", q):
        hit = [e for e in pool if e["action"] == act]
        reqs = len({e["request_id"] for e in hit})
        return out(f"{_n(len(hit), 'check')} ended in “{act}” in {span}, across {_n(reqs, 'request')}.{note}", "count_action",
                   [e["id"] for e in hit])

    if re.search(r"catch|caught|threat|attack|risk|found|top|common", q):
        flagged = [e for e in pool if e["action"] not in ("allow", "log") and e["top_check"]]
        if not flagged:
            return out(f"The guard didn't need to act on anything in {span}.{note}", "caught")
        c = Counter(e["top_check"] for e in flagged).most_common()
        acts = Counter(e["action"] for e in flagged)
        return out(f"In {span} the guard acted on {_n(len(flagged), 'check')}: "
                   + ", ".join(f"{CHECK_NAMES.get(k, k)} {v}" for k, v in c) + ". Actions: "
                   + ", ".join(f"{k} {v}" for k, v in acts.most_common()) + f".{note}", "caught", [e["id"] for e in flagged])

    if re.search(r"how many|total|traffic|volume|requests", q):
        return out(f"{_n(len(pool), 'check')} across {_n(len({e['request_id'] for e in pool}), 'request')} in {span}.{note}", "volume")

    return out("I can answer questions like:\n• " + "\n• ".join(EXAMPLES), "help", examples=EXAMPLES)
