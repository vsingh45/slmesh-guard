"""Dashboard helpers for policies: validation, plain-English rules, and 7-day impact preview."""
from __future__ import annotations

import re
from typing import Any

import yaml

from .models import CHECKS, Action, Finding, Stage, ToolInfo
from .policy import Policy

TOP_KEYS = set(Policy.model_fields)
STAGES = {s.value for s in Stage}


def validate(text: str) -> dict[str, Any]:
    """{valid, error, line, warnings, policy}. Warnings catch typos that pydantic would silently ignore."""
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        return {"valid": False, "error": f"YAML error: {getattr(e, 'problem', e)}", "line": mark.line + 1 if mark else None,
                "warnings": [], "policy": None}
    if not isinstance(data, dict):
        return {"valid": False, "error": "A policy is a YAML mapping (key: value pairs).", "line": 1, "warnings": [], "policy": None}
    warnings = [f"Unknown setting '{k}' is ignored." + _hint(k, TOP_KEYS) for k in data if k not in TOP_KEYS]
    for stage, acts in (data.get("actions") or {}).items():
        if stage not in STAGES:
            warnings.append(f"Unknown stage '{stage}' under actions." + _hint(stage, STAGES))
        for check in (acts or {}):
            if check not in CHECKS:
                warnings.append(f"Unknown check '{check}' under actions.{stage}." + _hint(check, set(CHECKS)))
    try:
        policy = Policy.from_yaml(text)
    except Exception as e:  # noqa: BLE001 - show any validation error to the person editing
        return {"valid": False, "error": _short(e), "line": None, "warnings": warnings, "policy": None}
    return {"valid": True, "error": None, "line": None, "warnings": warnings, "policy": policy.model_dump(mode="json")}


def _short(e: Exception) -> str:
    lines = [ln.strip() for ln in str(e).splitlines() if ln.strip() and "pydantic.dev" not in ln]
    return "; ".join(lines[:4])


def _hint(word: str, options: set[str]) -> str:
    import difflib
    close = difflib.get_close_matches(word, sorted(options), n=1)
    return f" Did you mean '{close[0]}'?" if close else ""


def policy_to_yaml(policy: Policy) -> str:
    return yaml.safe_dump(policy.model_dump(mode="json", exclude_none=True), sort_keys=False, allow_unicode=True)


# ---- plain-English rules ----------------------------------------------------------------

_TOOL_ALIASES = {"refund": ("refund_order", "amount"), "payment": ("transfer_funds", "amount"),
                 "transfer": ("transfer_funds", "amount"), "payout": ("transfer_funds", "amount")}
_CHECK_WORDS = [("prompt injection", "prompt_injection"), ("injection", "prompt_injection"), ("secret", "secrets_pii"),
                ("key", "secrets_pii"), ("pii", "secrets_pii"), ("leak", "exfiltration"), ("exfiltration", "exfiltration"),
                ("dangerous", "dangerous_tool_call"), ("risky tool", "dangerous_tool_call")]
_STAGE_WORDS = [("tool output", "tool_output"), ("tool result", "tool_output"), ("tool call", "tool_call"),
                ("user input", "input"), ("user message", "input"), ("input", "input"), ("answer", "output"), ("output", "output")]
_ACTIONS = ("block", "redact", "hold", "log", "allow")

EXAMPLES = [
    "refunds over $200 need approval",
    "always ask a person before transfer_funds",
    "never allow delete_files",
    "block emails outside acme.com",
    "block prompt injection in tool outputs",
    "block everything when the guard is down",
    "limit to 300 requests per minute",
]


class RuleError(ValueError):
    pass


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def parse_rule(sentence: str) -> tuple[dict[str, Any], str]:
    """Plain English → (policy patch, one-line summary). Raises RuleError with a hint."""
    s = " ".join(sentence.lower().replace("’", "'").split()).rstrip(".")
    if not s:
        raise RuleError("Type a rule, for example: " + EXAMPLES[0])

    if m := re.search(r"(?:block|stop|deny|disallow|hold|ask).{0,30}\b(?:emails?|mail)\b.{0,30}?(?:outside|other than|except|not (?:to|in))\s+@?([a-z0-9.-]+\.[a-z]{2,})", s):
        act = "hold" if re.match(r"(hold|ask)", s) else "block"
        d = m.group(1)
        return ({"tools": {"external_email": {"allowed_domains": [d], "action": act}}},
                f"Emails to anyone outside {d} will be {act}ed." if act == "block" else f"Emails outside {d} will be held for approval.")

    if m := re.search(r"\b(?:fail|fails)\s+(closed|open)\b", s) or re.search(r"\b(block|allow)\b.{0,25}\b(?:when|if)\b.{0,15}\bguard\b.{0,12}\b(?:is )?(?:down|unavailable|offline)", s):
        mode = {"closed": "closed", "open": "open", "block": "closed", "allow": "open"}[m.group(1)]
        return {"fail_mode": mode}, f"If SLMesh is unavailable, checks will be {'blocked' if mode == 'closed' else 'allowed and logged'}."

    if m := re.search(r"(\d+)\s*(?:requests?|calls?|checks?)\s*(?:per|/|a)\s*min", s):
        return {"rate_limit_rpm": int(m.group(1))}, f"Rate limit: {m.group(1)} requests per minute."

    if m := re.match(r"(.+?)\s+(?:over|above|more than|greater than|exceeding|>)\s*\$?([\d,]+(?:\.\d+)?)\s*(.*)", s):
        subject, limit, rest = m.groups()
        tool, arg = _resolve_tool(subject)
        act = "block" if re.search(r"block|deny|denied|not allowed|never", rest) else "hold"
        return ({"tools": {"limits": [{"tool": tool, "argument": arg, "max": _num(limit), "action": act}]}},
                f"{tool} with {arg} over {limit} will be {'blocked' if act == 'block' else 'held for a person to approve'}.")

    if m := re.match(r"(?:always )?(?:ask|hold|need|needs|require|requires)\b.{0,30}?\b(?:before|for|on)\s+(?:the\s+)?(?:tool\s+)?([a-z][a-z0-9_]+)$", s):
        t = m.group(1)
        return {"tools": {"hold": [t]}}, f"Every call to {t} will be held for a person to approve."

    if m := re.match(r"(?:never allow|never let (?:the agent )?(?:use|call)|don't allow|do not allow|deny|ban|disable)\s+(?:the\s+)?(?:tool\s+)?([a-z][a-z0-9_]+)$", s):
        t = m.group(1)
        return {"tools": {"deny": [t]}}, f"Calls to {t} will always be blocked."

    if m := re.match(rf"({'|'.join(_ACTIONS)})\s+(.+?)\s+(?:in|at|on|for)\s+(.+)$", s):
        act, what, where = m.groups()
        check = next((c for w, c in _CHECK_WORDS if w in what), None)
        stage = next((st for w, st in _STAGE_WORDS if w in where), None)
        if check and stage:
            return ({"actions": {stage: {check: act}}},
                    f"{check.replace('_', ' ').capitalize()} at the {stage.replace('_', ' ')} stage will be: {act}.")

    raise RuleError("I couldn't turn that into a rule. Try one of: " + "; ".join(f"“{e}”" for e in EXAMPLES[:5]))


def _resolve_tool(subject: str) -> tuple[str, str]:
    subject = re.sub(r"\b(an?|the|any|all)\b", "", subject).strip()
    if m := re.match(r"([a-z][a-z0-9]*_[a-z0-9_]+)(?:\.|\s+)?([a-z_]+)?$", subject):
        return m.group(1), m.group(2) or "amount"
    word = re.sub(r"(es|s)$", "", subject.split()[0]) if subject else ""
    for k, v in _TOOL_ALIASES.items():
        if word.startswith(k) or subject.startswith(k):
            return v
    raise RuleError(f"Which tool is '{subject}'? Use the function name, like refund_order amount over $200.")


def merge_patch(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in patch.items():
        cur = out.get(k)
        if isinstance(v, dict) and isinstance(cur, dict):
            out[k] = merge_patch(cur, v)
        elif isinstance(v, list) and isinstance(cur, list):
            merged = list(cur)
            for item in v:
                if isinstance(item, dict) and "tool" in item:  # limits: replace same tool + argument
                    merged = [x for x in merged if not (isinstance(x, dict) and x.get("tool") == item["tool"]
                                                         and x.get("argument") == item.get("argument"))]
                if item not in merged:
                    merged.append(item)
            out[k] = merged
        else:
            out[k] = v
    return out


def apply_rule(base_yaml: str, sentence: str) -> dict[str, Any]:
    patch, summary = parse_rule(sentence)
    try:
        base = yaml.safe_load(base_yaml) or {}
    except yaml.YAMLError as e:
        raise RuleError(f"The current YAML has an error, fix it first: {e}") from e
    merged = merge_patch(base if isinstance(base, dict) else {}, patch)
    return {"yaml": yaml.safe_dump(merged, sort_keys=False, allow_unicode=True), "summary": summary, "patch": patch}


def suggest_rules(event: dict[str, Any]) -> list[str]:
    """Rule sentences an operator might want after looking at one event."""
    out: list[str] = []
    if event.get("tool_name"):
        out += [f"always ask a person before {event['tool_name']}", f"never allow {event['tool_name']}"]
    if event.get("top_check") and event["stage"] in STAGES:
        stage = event["stage"].replace("_", " ")
        word = {"prompt_injection": "prompt injection", "secrets_pii": "secrets", "exfiltration": "exfiltration",
                "dangerous_tool_call": "dangerous tool calls"}.get(event["top_check"])
        if word:
            out += [f"block {word} in {stage}", f"log {word} in {stage}"]
    return out


# ---- impact preview ------------------------------------------------------------------------

def replay(policy: Policy, ev: dict[str, Any]) -> tuple[Action, list[str], bool]:
    """What `policy` would decide for a stored event. Third value: True if the stored findings were approximate."""
    approx = not ev["findings"]
    if approx and ev.get("top_check") and ev["action"] != "allow":  # v0.1 event: only the top check survives
        findings = [Finding(check=ev["top_check"], label="risk", probability=ev["probability"] or 1.0,
                            node=ev["node"] if ev["node"] in ("cheap", "slm", "big", "rule") else "cheap")]
    else:
        findings = [Finding.model_validate(f) for f in ev["findings"]]
    tool = ToolInfo(name=ev["tool_name"], arguments=ev["tool_args"] or {}) if ev.get("tool_name") else None
    d = policy.decide(Stage(ev["stage"]), findings, tool, tool.arguments if tool else None)
    return d.action, d.reasons, approx


def preview(current: Policy, candidate: Policy, events: list[dict[str, Any]], samples: int = 8) -> dict[str, Any]:
    changes: dict[str, int] = {}
    shown: list[dict[str, Any]] = []
    skipped = approx_n = replayed = 0
    for ev in events:
        if not ev["guard_available"] or (ev.get("agent") or "").startswith("demo:"):
            skipped += 1
            continue
        old, _, a1 = replay(current, ev)
        new, reasons, a2 = replay(candidate, ev)
        replayed += 1
        approx_n += a1 or a2
        if old != new:
            key = f"{old.value} → {new.value}"
            changes[key] = changes.get(key, 0) + 1
            if len(shown) < samples:
                shown.append({"event_id": ev["id"], "stage": ev["stage"], "agent": ev["agent"], "excerpt": ev["excerpt"],
                              "was": old.value, "would_be": new.value, "reasons": reasons, "created_at": ev["created_at"]})
    notes = []
    if (candidate.tools.external_email or current.tools.external_email):
        notes.append("Outside-email rules can't be replayed: addresses are masked in stored events.")
    if approx_n:
        notes.append(f"{approx_n} older events only kept their top finding, so their replay is approximate.")
    return {"events_replayed": replayed, "skipped": skipped, "changed": sum(changes.values()), "changes": changes,
            "samples": shown, "notes": notes}
