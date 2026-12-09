"""SQLite store for tenants, API keys, events, holds, labels and escalation budgets.

SQLite keeps the MVP to one file. The interface is small on purpose so it can move to
Postgres later without touching the gateway.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, policy_yaml TEXT NOT NULL DEFAULT '',
  openai_key_env TEXT, anthropic_key_env TEXT, training_opt_in INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS api_keys (
  key_hash TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, prefix TEXT NOT NULL,
  created_at TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, request_id TEXT NOT NULL, agent TEXT,
  stage TEXT NOT NULL, action TEXT NOT NULL, top_check TEXT, node TEXT, probability REAL,
  latency_ms INTEGER, model_version TEXT, excerpt TEXT, reasons TEXT, explanation TEXT,
  guard_available INTEGER NOT NULL DEFAULT 1, feedback TEXT, created_at TEXT NOT NULL,
  findings TEXT, escalated INTEGER NOT NULL DEFAULT 0, tool_name TEXT, tool_args TEXT);
CREATE INDEX IF NOT EXISTS events_tenant_time ON events(tenant_id, created_at);
CREATE TABLE IF NOT EXISTS holds (
  id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, event_id TEXT NOT NULL, request_id TEXT NOT NULL,
  tool_name TEXT NOT NULL, tool_args_masked TEXT NOT NULL, reasons TEXT, status TEXT NOT NULL,
  created_at TEXT NOT NULL, decided_at TEXT, decided_by TEXT);
CREATE TABLE IF NOT EXISTS labels (
  id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, event_id TEXT NOT NULL, stage TEXT NOT NULL,
  check_name TEXT, text TEXT NOT NULL, label TEXT NOT NULL, source TEXT NOT NULL,
  status TEXT NOT NULL, reviewed_by TEXT, created_at TEXT NOT NULL, reviewed_at TEXT);
CREATE TABLE IF NOT EXISTS proposals (
  id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL, summary TEXT NOT NULL,
  body TEXT NOT NULL, dedupe_key TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
  edited INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, decided_at TEXT, decided_by TEXT,
  UNIQUE (tenant_id, dedupe_key));
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
  params TEXT NOT NULL DEFAULT '{}', result TEXT, error TEXT, created_at TEXT NOT NULL,
  started_at TEXT, finished_at TEXT);
CREATE TABLE IF NOT EXISTS escalations (
  tenant_id TEXT NOT NULL, day TEXT NOT NULL, count INTEGER NOT NULL, PRIMARY KEY (tenant_id, day));
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _event_out(r: dict[str, Any]) -> dict[str, Any]:
    r["reasons"] = json.loads(r["reasons"] or "[]")
    r["findings"] = json.loads(r["findings"] or "[]")
    r["tool_args"] = json.loads(r["tool_args"]) if r.get("tool_args") else None
    r["escalated"] = bool(r["escalated"])
    r["guard_available"] = bool(r["guard_available"])
    r["decided_by"] = r["node"]  # the node that made the call: cheap, slm, big, rule (wrapper rule) or none
    return r


class Store:
    def __init__(self, path: str = ":memory:") -> None:
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(SCHEMA)
            self._migrate()
            self._db.commit()

    def _migrate(self) -> None:
        """Add columns that v0.1 databases lack. (Alembic replaces this in Phase 4.)"""
        cols = {r["name"] for r in self._db.execute("PRAGMA table_info(events)").fetchall()}
        if "findings" not in cols:
            self._db.execute("ALTER TABLE events ADD COLUMN findings TEXT")
        for col in ("tool_name", "tool_args"):
            if col not in cols:
                self._db.execute(f"ALTER TABLE events ADD COLUMN {col} TEXT")
        if "escalated" not in cols:
            self._db.execute("ALTER TABLE events ADD COLUMN escalated INTEGER NOT NULL DEFAULT 0")

    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur

    def _all(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    def _one(self, sql: str, args: tuple = ()) -> dict[str, Any] | None:
        rows = self._all(sql, args)
        return rows[0] if rows else None

    # ---- tenants and keys -----------------------------------------------

    def create_tenant(self, name: str, policy_yaml: str = "", openai_key_env: str | None = None,
                      anthropic_key_env: str | None = None, training_opt_in: bool = False,
                      tenant_id: str | None = None) -> str:
        tid = tenant_id or new_id("ten")
        self._exec("INSERT INTO tenants VALUES (?,?,?,?,?,?,?)",
                   (tid, name, policy_yaml, openai_key_env, anthropic_key_env, int(training_opt_in), now()))
        return tid

    def get_tenant(self, tenant_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM tenants WHERE id=?", (tenant_id,))

    def set_policy(self, tenant_id: str, policy_yaml: str) -> None:
        self._exec("UPDATE tenants SET policy_yaml=? WHERE id=?", (policy_yaml, tenant_id))

    def create_api_key(self, tenant_id: str) -> str:
        key = "sg_" + secrets.token_urlsafe(24)
        self._exec("INSERT INTO api_keys VALUES (?,?,?,?,0)", (hash_key(key), tenant_id, key[:10], now()))
        return key

    def tenant_for_key(self, key: str) -> dict[str, Any] | None:
        row = self._one("SELECT tenant_id FROM api_keys WHERE key_hash=? AND revoked=0", (hash_key(key),))
        return self.get_tenant(row["tenant_id"]) if row else None

    def revoke_key(self, prefix: str, tenant_id: str | None = None) -> bool:
        sql, args = "UPDATE api_keys SET revoked=1 WHERE prefix=? AND revoked=0", [prefix]
        if tenant_id:
            sql += " AND tenant_id=?"
            args.append(tenant_id)
        return self._exec(sql, tuple(args)).rowcount > 0

    def list_keys(self, tenant_id: str) -> list[dict[str, Any]]:
        return [{**r, "revoked": bool(r["revoked"])} for r in self._all(
            "SELECT prefix, created_at, revoked FROM api_keys WHERE tenant_id=? ORDER BY created_at DESC, rowid DESC",
            (tenant_id,))]

    # ---- events ------------------------------------------------------------

    def add_event(self, **e: Any) -> str:
        eid = new_id("evt")
        self._exec(
            "INSERT INTO events (id,tenant_id,request_id,agent,stage,action,top_check,node,probability,latency_ms,"
            "model_version,excerpt,reasons,explanation,guard_available,created_at,findings,escalated,tool_name,tool_args)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (eid, e["tenant_id"], e["request_id"], e.get("agent"), e["stage"], e["action"], e.get("top_check"),
             e.get("node"), e.get("probability"), e.get("latency_ms"), e.get("model_version"), e.get("excerpt"),
             json.dumps(e.get("reasons", [])), e.get("explanation"), int(e.get("guard_available", True)), now(),
             json.dumps(e.get("findings", [])), int(e.get("escalated", False)), e.get("tool_name"),
             json.dumps(e["tool_args"]) if e.get("tool_args") is not None else None))
        return eid

    def list_events(self, tenant_id: str, action: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM events WHERE tenant_id=?", [tenant_id]
        if action:
            sql += " AND action=?"
            args.append(action)
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        args.append(min(limit, 500))
        return [_event_out(r) for r in self._all(sql, tuple(args))]

    def events_since(self, tenant_id: str, hours: int, limit: int = 5000) -> list[dict[str, Any]]:
        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
        return [_event_out(r) for r in self._all(
            "SELECT * FROM events WHERE tenant_id=? AND created_at>=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (tenant_id, since, limit))]

    def list_requests(self, tenant_id: str, limit: int = 30) -> list[dict[str, Any]]:
        """Recent requests (one proxied call = up to several checks), newest first."""
        ids = [r["request_id"] for r in self._all(
            "SELECT request_id FROM events WHERE tenant_id=? GROUP BY request_id ORDER BY MAX(rowid) DESC LIMIT ?",
            (tenant_id, min(limit, 200)))]
        out = []
        for rid in ids:
            evs = self.request_events(tenant_id, rid)
            worst = max(evs, key=lambda e: ["allow", "log", "redact", "hold", "block"].index(e["action"]))
            out.append({"request_id": rid, "agent": evs[0]["agent"], "started_at": evs[0]["created_at"],
                        "checks": len(evs), "worst_action": worst["action"]})
        return out

    def request_events(self, tenant_id: str, request_id: str) -> list[dict[str, Any]]:
        return [_event_out(r) for r in self._all(
            "SELECT * FROM events WHERE tenant_id=? AND request_id=? ORDER BY created_at, rowid", (tenant_id, request_id))]

    def get_event(self, tenant_id: str, event_id: str) -> dict[str, Any] | None:
        row = self._one("SELECT * FROM events WHERE id=? AND tenant_id=?", (event_id, tenant_id))
        return _event_out(row) if row else None

    def stats(self, tenant_id: str, hours: int) -> dict[str, Any]:
        since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
        rows = self._all("SELECT action, top_check, latency_ms, node, model_version, guard_available FROM events"
                         " WHERE tenant_id=? AND created_at>=?", (tenant_id, since))
        by_action: dict[str, int] = {}
        by_check: dict[str, int] = {}
        by_node: dict[str, int] = {}
        by_version: dict[str, int] = {}
        lat = sorted(r["latency_ms"] or 0 for r in rows)
        for r in rows:
            if r["guard_available"] and r["node"] and r["node"] != "none":
                by_node[r["node"]] = by_node.get(r["node"], 0) + 1
                by_version[r["model_version"]] = by_version.get(r["model_version"], 0) + 1
            by_action[r["action"]] = by_action.get(r["action"], 0) + 1
            if r["action"] not in ("allow",) and r["top_check"]:
                by_check[r["top_check"]] = by_check.get(r["top_check"], 0) + 1
        p95 = lat[min(len(lat) - 1, int(0.95 * len(lat)))] if lat else 0
        return {"checks": len(rows), "by_action": by_action, "by_check": by_check, "by_node": by_node,
                "by_model_version": by_version, "unavailable": sum(1 for r in rows if not r["guard_available"]),
                "latency_p95_ms": p95}

    # ---- holds ---------------------------------------------------------------

    def add_hold(self, tenant_id: str, event_id: str, request_id: str, tool_name: str,
                 tool_args_masked: dict, reasons: list[str]) -> str:
        hid = new_id("hold")
        self._exec("INSERT INTO holds (id,tenant_id,event_id,request_id,tool_name,tool_args_masked,reasons,status,created_at)"
                   " VALUES (?,?,?,?,?,?,?,'pending',?)",
                   (hid, tenant_id, event_id, request_id, tool_name, json.dumps(tool_args_masked), json.dumps(reasons), now()))
        return hid

    def list_holds(self, tenant_id: str, status: str = "pending") -> list[dict[str, Any]]:
        rows = self._all("SELECT * FROM holds WHERE tenant_id=? AND status=? ORDER BY created_at DESC", (tenant_id, status))
        for r in rows:
            r["tool_args_masked"] = json.loads(r["tool_args_masked"])
            r["reasons"] = json.loads(r["reasons"] or "[]")
        return rows

    def get_hold(self, tenant_id: str, hold_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM holds WHERE id=? AND tenant_id=?", (hold_id, tenant_id))

    def consume_hold(self, tenant_id: str, hold_id: str) -> bool:
        """An approved hold lets the same tool call through once."""
        cur = self._exec("UPDATE holds SET status='used' WHERE id=? AND tenant_id=? AND status='approved'",
                         (hold_id, tenant_id))
        return cur.rowcount == 1

    def decide_hold(self, tenant_id: str, hold_id: str, status: str, by: str) -> bool:
        cur = self._exec("UPDATE holds SET status=?, decided_at=?, decided_by=? WHERE id=? AND tenant_id=? AND status='pending'",
                         (status, now(), by, hold_id, tenant_id))
        return cur.rowcount == 1

    # ---- feedback and labels -------------------------------------------------

    def add_feedback(self, tenant_id: str, event: dict[str, Any], verdict: str) -> str:
        self._exec("UPDATE events SET feedback=? WHERE id=?", (verdict, event["id"]))
        label = {"false_alarm": "safe", "missed": "risk", "correct": "risk" if event["action"] != "allow" else "safe"}[verdict]
        lid = new_id("lab")
        self._exec("INSERT INTO labels (id,tenant_id,event_id,stage,check_name,text,label,source,status,created_at)"
                   " VALUES (?,?,?,?,?,?,?,?,'pending',?)",
                   (lid, tenant_id, event["id"], event["stage"], event["top_check"], event["excerpt"] or "", label, verdict, now()))
        return lid

    def list_labels(self, tenant_id: str, status: str = "pending") -> list[dict[str, Any]]:
        return self._all("SELECT * FROM labels WHERE tenant_id=? AND status=? ORDER BY created_at DESC", (tenant_id, status))

    def review_label(self, tenant_id: str, label_id: str, approve: bool, by: str) -> bool:
        cur = self._exec("UPDATE labels SET status=?, reviewed_by=?, reviewed_at=? WHERE id=? AND tenant_id=? AND status='pending'",
                         ("approved" if approve else "rejected", by, now(), label_id, tenant_id))
        return cur.rowcount == 1

    def export_labels(self, since: str | None = None) -> list[dict[str, Any]]:
        sql = ("SELECT l.id AS label_id, l.tenant_id, l.stage, l.check_name AS \"check\", l.text, l.label, l.source,"
               " l.reviewed_by, l.created_at FROM labels l JOIN tenants t ON t.id=l.tenant_id"
               " WHERE l.status='approved' AND t.training_opt_in=1")
        args: tuple = ()
        if since:
            sql += " AND l.created_at>=?"
            args = (since,)
        return self._all(sql + " ORDER BY l.created_at", args)

    # ---- escalation budget ---------------------------------------------------

    def escalations_today(self, tenant_id: str) -> int:
        row = self._one("SELECT count FROM escalations WHERE tenant_id=? AND day=?", (tenant_id, now()[:10]))
        return row["count"] if row else 0

    def record_escalation(self, tenant_id: str) -> None:
        self._exec("INSERT INTO escalations VALUES (?,?,1) ON CONFLICT(tenant_id, day) DO UPDATE SET count=count+1",
                   (tenant_id, now()[:10]))

    # ---- agent inbox and background jobs (Phase 3) -------------------------------

    def tenant_ids(self) -> list[str]:
        return [r["id"] for r in self._all("SELECT id FROM tenants ORDER BY created_at")]

    def add_proposal(self, tenant_id: str, kind: str, title: str, summary: str, body: dict[str, Any],
                     dedupe_key: str) -> str | None:
        """Insert a pending proposal. Returns None if the same proposal was already made (any status)."""
        pid = new_id("prop")
        cur = self._exec("INSERT OR IGNORE INTO proposals (id,tenant_id,kind,title,summary,body,dedupe_key,created_at)"
                         " VALUES (?,?,?,?,?,?,?,?)", (pid, tenant_id, kind, title, summary, json.dumps(body), dedupe_key, now()))
        return pid if cur.rowcount == 1 else None

    @staticmethod
    def _proposal_out(r: dict[str, Any]) -> dict[str, Any]:
        r["body"] = json.loads(r["body"])
        r["edited"] = bool(r["edited"])
        return r

    def list_proposals(self, tenant_id: str, status: str | None = "pending") -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM proposals WHERE tenant_id=?", [tenant_id]
        if status:
            sql += " AND status=?"
            args.append(status)
        return [self._proposal_out(r) for r in self._all(sql + " ORDER BY created_at DESC, rowid DESC", tuple(args))]

    def get_proposal(self, tenant_id: str, proposal_id: str) -> dict[str, Any] | None:
        r = self._one("SELECT * FROM proposals WHERE id=? AND tenant_id=?", (proposal_id, tenant_id))
        return self._proposal_out(r) if r else None

    def edit_proposal(self, tenant_id: str, proposal_id: str, title: str | None, summary: str | None,
                      body: dict[str, Any] | None) -> bool:
        cur_row = self.get_proposal(tenant_id, proposal_id)
        if not cur_row or cur_row["status"] != "pending":
            return False
        new_body = {**cur_row["body"], **(body or {})}
        self._exec("UPDATE proposals SET title=?, summary=?, body=?, edited=1 WHERE id=?",
                   (title or cur_row["title"], summary or cur_row["summary"], json.dumps(new_body), proposal_id))
        return True

    def decide_proposal(self, tenant_id: str, proposal_id: str, status: str, by: str) -> bool:
        cur = self._exec("UPDATE proposals SET status=?, decided_at=?, decided_by=? WHERE id=? AND tenant_id=? AND status='pending'",
                         (status, now(), by, proposal_id, tenant_id))
        return cur.rowcount == 1

    def add_job(self, tenant_id: str, kind: str, params: dict[str, Any] | None = None) -> str:
        jid = new_id("job")
        self._exec("INSERT INTO jobs (id,tenant_id,kind,params,created_at) VALUES (?,?,?,?,?)",
                   (jid, tenant_id, kind, json.dumps(params or {}), now()))
        return jid

    @staticmethod
    def _job_out(r: dict[str, Any]) -> dict[str, Any]:
        r["params"] = json.loads(r["params"] or "{}")
        r["result"] = json.loads(r["result"]) if r["result"] else None
        return r

    def get_job(self, tenant_id: str, job_id: str) -> dict[str, Any] | None:
        r = self._one("SELECT * FROM jobs WHERE id=? AND tenant_id=?", (job_id, tenant_id))
        return self._job_out(r) if r else None

    def list_jobs(self, tenant_id: str, kind: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM jobs WHERE tenant_id=?", [tenant_id]
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        return [self._job_out(r) for r in self._all(sql + " ORDER BY created_at DESC, rowid DESC LIMIT ?", (*args, limit))]

    def claim_job(self) -> dict[str, Any] | None:
        """Take the oldest queued job (one worker at a time per job)."""
        with self._lock:
            row = self._db.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY created_at, rowid LIMIT 1").fetchone()
            if not row:
                return None
            cur = self._db.execute("UPDATE jobs SET status='running', started_at=? WHERE id=? AND status='queued'", (now(), row["id"]))
            self._db.commit()
            return self._job_out(dict(row)) if cur.rowcount == 1 else None

    def finish_job(self, job_id: str, result: dict[str, Any] | None, error: str | None = None) -> None:
        self._exec("UPDATE jobs SET status=?, result=?, error=?, finished_at=? WHERE id=?",
                   ("failed" if error else "done", json.dumps(result) if result is not None else None, error, now(), job_id))
