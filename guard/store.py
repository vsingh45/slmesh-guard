"""Database for tenants, API keys, events, holds, labels, proposals, jobs and more.

Runs on SQLAlchemy so one code path serves SQLite (dev, tests) and Postgres (production). The schema lives
in Alembic migrations (guard/migrations); `Store` upgrades to the latest on start. Queries are plain portable
SQL with `?` placeholders. The interface is small on purpose so the gateway never sees the database.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.pool import StaticPool

MIGRATIONS = str(Path(__file__).parent / "migrations")


def resolve_url(path_or_url: str) -> str:
    """`guard.db` or `:memory:` → SQLite URL; a full SQLAlchemy URL passes through (postgresql+psycopg://...)."""
    if "://" in path_or_url:
        return path_or_url.replace("postgresql://", "postgresql+psycopg://", 1).replace("postgres://", "postgresql+psycopg://", 1)
    return "sqlite://" if path_or_url == ":memory:" else f"sqlite:///{path_or_url}"


def make_engine(path_or_url: str) -> Engine:
    url = resolve_url(path_or_url)
    if url.startswith("sqlite"):
        kw: dict[str, Any] = {"connect_args": {"check_same_thread": False, "timeout": 30}}
        if url == "sqlite://":
            kw["poolclass"] = StaticPool  # one shared connection so :memory: survives between calls
        eng = create_engine(url, **kw)

        @event.listens_for(eng, "connect")
        def _pragmas(dbapi, _rec):  # noqa: ANN001
            dbapi.execute("PRAGMA journal_mode=WAL" if url != "sqlite://" else "PRAGMA foreign_keys=OFF")
        return eng
    return create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=10)


def migrate(engine: Engine) -> None:
    """Bring the database to the latest schema. A pre-migration (v0.1/v0.2) database is carried over table by table."""
    with engine.begin() as conn:
        if conn.dialect.name == "postgresql":  # several replicas starting together: one migrates, the rest wait
            conn.execute(text("SELECT pg_advisory_xact_lock(727274)"))
        insp = inspect(conn)
        legacy = insp.has_table("events") and not insp.has_table("alembic_version")
        old_tables = [t for t in insp.get_table_names() if legacy and t != "sqlite_sequence"]
        for t in old_tables:
            conn.execute(text(f'ALTER TABLE "{t}" RENAME TO "legacy_{t}"'))
        for ix in ("events_tenant_time", "events_request", "jobs_status"):
            conn.execute(text(f"DROP INDEX IF EXISTS {ix}")) if legacy else None
        cfg = Config()
        cfg.set_main_option("script_location", MIGRATIONS)
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
        insp = inspect(conn)
        for t in old_tables:
            old = {c["name"] for c in insp.get_columns(f"legacy_{t}")}
            new = [c["name"] for c in insp.get_columns(t) if c["name"] != "seq"]
            cols = ", ".join(f'"{c}"' for c in new if c in old)
            order = " ORDER BY created_at" if "created_at" in old else ""
            conn.execute(text(f'INSERT INTO "{t}" ({cols}) SELECT {cols} FROM "legacy_{t}"{order}'))
            conn.execute(text(f'DROP TABLE "legacy_{t}"'))


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _event_out(r: dict[str, Any]) -> dict[str, Any]:
    r.pop("seq", None)
    r["reasons"] = json.loads(r["reasons"] or "[]")
    r["findings"] = json.loads(r["findings"] or "[]")
    r["tool_args"] = json.loads(r["tool_args"]) if r.get("tool_args") else None
    r["escalated"] = bool(r["escalated"])
    r["guard_available"] = bool(r["guard_available"])
    r["decided_by"] = r["node"]  # the node that made the call: cheap, slm, big, rule (wrapper rule) or none
    return r


def _q(sql: str, args: tuple) -> tuple[str, dict[str, Any]]:
    """`?` placeholders → named parameters."""
    params = {f"p{i}": v for i, v in enumerate(args)}
    it = iter(range(len(args)))
    return re.sub(r"\?", lambda _m: f":p{next(it)}", sql), params


class Done:
    """Result of a write: how many rows it touched."""
    def __init__(self, rowcount: int) -> None:
        self.rowcount = rowcount


class Store:
    def __init__(self, path: str = ":memory:") -> None:
        self.engine = make_engine(path)
        self.dialect = self.engine.dialect.name
        migrate(self.engine)

    def _exec(self, sql: str, args: tuple = ()) -> Done:
        s, p = _q(sql, args)
        with self.engine.begin() as c:
            return Done(c.execute(text(s), p).rowcount)

    def _all(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        s, p = _q(sql, args)
        with self.engine.connect() as c:
            if self.dialect == "postgresql":
                c.execution_options(isolation_level="AUTOCOMMIT")  # a read needs no BEGIN and ROLLBACK round trips
            return [dict(r._mapping) for r in c.execute(text(s), p)]

    def _one(self, sql: str, args: tuple = ()) -> dict[str, Any] | None:
        rows = self._all(sql, args)
        return rows[0] if rows else None

    # ---- tenants and keys -----------------------------------------------

    def create_tenant(self, name: str, policy_yaml: str = "", openai_key_env: str | None = None,
                      anthropic_key_env: str | None = None, training_opt_in: bool = False,
                      tenant_id: str | None = None) -> str:
        tid = tenant_id or new_id("ten")
        self._exec("INSERT INTO tenants (id,name,policy_yaml,openai_key_env,anthropic_key_env,training_opt_in,created_at) VALUES (?,?,?,?,?,?,?)",
                   (tid, name, policy_yaml, openai_key_env, anthropic_key_env, int(training_opt_in), now()))
        return tid

    def get_tenant(self, tenant_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM tenants WHERE id=?", (tenant_id,))

    def tenant(self, tenant_id: str) -> dict[str, Any]:
        row = self.get_tenant(tenant_id)
        if row is None:
            raise KeyError(tenant_id)
        return row

    def set_policy(self, tenant_id: str, policy_yaml: str) -> None:
        self._exec("UPDATE tenants SET policy_yaml=? WHERE id=?", (policy_yaml, tenant_id))

    def create_api_key(self, tenant_id: str) -> str:
        key = "sg_" + secrets.token_urlsafe(24)
        self._exec("INSERT INTO api_keys (key_hash,tenant_id,prefix,created_at,revoked) VALUES (?,?,?,?,0)", (hash_key(key), tenant_id, key[:10], now()))
        return key

    def tenant_for_key(self, key: str) -> dict[str, Any] | None:
        return self._one("SELECT t.* FROM api_keys k JOIN tenants t ON t.id=k.tenant_id WHERE k.key_hash=? AND k.revoked=0", (hash_key(key),))

    def revoke_key(self, prefix: str, tenant_id: str | None = None) -> bool:
        sql, args = "UPDATE api_keys SET revoked=1 WHERE prefix=? AND revoked=0", [prefix]
        if tenant_id:
            sql += " AND tenant_id=?"
            args.append(tenant_id)
        return self._exec(sql, tuple(args)).rowcount > 0

    def list_keys(self, tenant_id: str) -> list[dict[str, Any]]:
        return [{**r, "revoked": bool(r["revoked"])} for r in self._all(
            "SELECT prefix, created_at, revoked FROM api_keys WHERE tenant_id=? ORDER BY created_at DESC",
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
        sql = "SELECT * FROM events WHERE tenant_id=?"
        args: list[Any] = [tenant_id]
        if action:
            sql += " AND action=?"
            args.append(action)
        sql += " ORDER BY seq DESC LIMIT ?"
        args.append(min(limit, 500))
        return [_event_out(r) for r in self._all(sql, tuple(args))]

    def events_since(self, tenant_id: str, hours: int, limit: int = 5000) -> list[dict[str, Any]]:
        since = (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds")
        return [_event_out(r) for r in self._all(
            "SELECT * FROM events WHERE tenant_id=? AND created_at>=? ORDER BY seq DESC LIMIT ?",
            (tenant_id, since, limit))]

    def list_requests(self, tenant_id: str, limit: int = 30) -> list[dict[str, Any]]:
        """Recent requests (one proxied call = up to several checks), newest first."""
        ids = [r["request_id"] for r in self._all(
            "SELECT request_id FROM events WHERE tenant_id=? GROUP BY request_id ORDER BY MAX(seq) DESC LIMIT ?",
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
            "SELECT * FROM events WHERE tenant_id=? AND request_id=? ORDER BY seq", (tenant_id, request_id))]

    def get_event(self, tenant_id: str, event_id: str) -> dict[str, Any] | None:
        row = self._one("SELECT * FROM events WHERE id=? AND tenant_id=?", (event_id, tenant_id))
        return _event_out(row) if row else None

    def stats(self, tenant_id: str, hours: int) -> dict[str, Any]:
        since = (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds")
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
        self._exec("INSERT INTO escalations (tenant_id,day,count) VALUES (?,?,1) ON CONFLICT(tenant_id, day) DO UPDATE SET count=escalations.count+1",
                   (tenant_id, now()[:10]))

    # ---- agent runs (Phase 5) ---------------------------------------------------------------

    AGENT_FIELDS = ("agent_enabled", "agent_provider", "agent_model", "agent_runs_per_day", "agent_tokens_per_day")

    def set_agent_settings(self, tenant_id: str, **kw: Any) -> None:
        for k, v in kw.items():
            if k in self.AGENT_FIELDS:
                self._exec(f"UPDATE tenants SET {k}=? WHERE id=?", (int(v) if isinstance(v, bool) else v, tenant_id))

    def add_agent_run(self, tenant_id: str, kind: str, goal: str, requested_by: str | None) -> str:
        rid = new_id("run")
        self._exec("INSERT INTO agent_runs (id,tenant_id,kind,goal,status,requested_by,created_at) VALUES (?,?,?,?,'queued',?,?)",
                   (rid, tenant_id, kind, goal, requested_by, now()))
        return rid

    @staticmethod
    def _run_out(r: dict[str, Any]) -> dict[str, Any]:
        r.pop("seq", None)
        for k in ("steps", "proposal_ids"):
            r[k] = json.loads(r[k]) if r.get(k) else []
        return r

    def get_agent_run(self, tenant_id: str, run_id: str) -> dict[str, Any] | None:
        r = self._one("SELECT * FROM agent_runs WHERE id=? AND tenant_id=?", (run_id, tenant_id))
        return self._run_out(r) if r else None

    def list_agent_runs(self, tenant_id: str, kind: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM agent_runs WHERE tenant_id=?", [tenant_id]
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        return [self._run_out(r) for r in self._all(sql + " ORDER BY seq DESC LIMIT ?", (*args, min(limit, 100)))]

    def update_agent_run(self, run_id: str, **kw: Any) -> None:
        cols = {"status", "provider", "model", "steps", "answer", "proposal_ids", "error", "tokens_in", "tokens_out", "finished_at"}
        for k, v in kw.items():
            if k in cols:
                self._exec(f"UPDATE agent_runs SET {k}=? WHERE id=?", (json.dumps(v) if k in ("steps", "proposal_ids") else v, run_id))

    def agent_usage_today(self, tenant_id: str) -> dict[str, int]:
        row = self._one("SELECT COUNT(*) AS runs, COALESCE(SUM(tokens_in+tokens_out),0) AS tokens FROM agent_runs"
                        " WHERE tenant_id=? AND created_at>=?", (tenant_id, now()[:10])) or {}
        return {"runs": int(row.get("runs") or 0), "tokens": int(row.get("tokens") or 0)}

    # ---- agent inbox and background jobs (Phase 3) -------------------------------

    def tenant_ids(self) -> list[str]:
        return [r["id"] for r in self._all("SELECT id FROM tenants ORDER BY created_at")]

    def add_proposal(self, tenant_id: str, kind: str, title: str, summary: str, body: dict[str, Any],
                     dedupe_key: str) -> str | None:
        """Insert a pending proposal. Returns None if the same proposal was already made (any status)."""
        pid = new_id("prop")
        cur = self._exec("INSERT INTO proposals (id,tenant_id,kind,title,summary,body,dedupe_key,created_at)"
                         " VALUES (?,?,?,?,?,?,?,?) ON CONFLICT (tenant_id, dedupe_key) DO NOTHING", (pid, tenant_id, kind, title, summary, json.dumps(body), dedupe_key, now()))
        return pid if cur.rowcount == 1 else None

    @staticmethod
    def _proposal_out(r: dict[str, Any]) -> dict[str, Any]:
        r.pop("seq", None)
        r["body"] = json.loads(r["body"])
        r["edited"] = bool(r["edited"])
        return r

    def list_proposals(self, tenant_id: str, status: str | None = "pending") -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM proposals WHERE tenant_id=?", [tenant_id]
        if status:
            sql += " AND status=?"
            args.append(status)
        return [self._proposal_out(r) for r in self._all(sql + " ORDER BY seq DESC", tuple(args))]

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
        r.pop("seq", None)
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
        return [self._job_out(r) for r in self._all(sql + " ORDER BY seq DESC LIMIT ?", (*args, limit))]

    def claim_job(self) -> dict[str, Any] | None:
        """Take the oldest queued job. The conditional UPDATE means two workers can never both get it."""
        for row in self._all("SELECT * FROM jobs WHERE status='queued' ORDER BY seq LIMIT 5"):
            if self._exec("UPDATE jobs SET status='running', started_at=? WHERE id=? AND status='queued'", (now(), row["id"])).rowcount == 1:
                return self._job_out(row)
        return None

    def finish_job(self, job_id: str, result: dict[str, Any] | None, error: str | None = None) -> None:
        self._exec("UPDATE jobs SET status=?, result=?, error=?, finished_at=? WHERE id=?",
                   ("failed" if error else "done", json.dumps(result) if result is not None else None, error, now(), job_id))

    # ---- provider keys (stored encrypted; see guard/crypto.py) ------------------------

    def put_provider_key(self, tenant_id: str, provider: str, ciphertext: str, wrapped_key: str, last4: str,
                         by: str | None = None) -> None:
        self._exec("DELETE FROM provider_keys WHERE tenant_id=? AND provider=?", (tenant_id, provider))
        self._exec("INSERT INTO provider_keys (tenant_id,provider,ciphertext,wrapped_key,last4,created_at,created_by)"
                   " VALUES (?,?,?,?,?,?,?)", (tenant_id, provider, ciphertext, wrapped_key, last4, now(), by))

    def get_provider_key_row(self, tenant_id: str, provider: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM provider_keys WHERE tenant_id=? AND provider=?", (tenant_id, provider))

    def list_provider_keys(self, tenant_id: str) -> list[dict[str, Any]]:
        return self._all("SELECT provider, last4, created_at, created_by FROM provider_keys WHERE tenant_id=? ORDER BY provider", (tenant_id,))

    def delete_provider_key(self, tenant_id: str, provider: str) -> bool:
        return self._exec("DELETE FROM provider_keys WHERE tenant_id=? AND provider=?", (tenant_id, provider)).rowcount == 1

    def all_provider_key_rows(self) -> list[dict[str, Any]]:
        return self._all("SELECT tenant_id, provider, wrapped_key FROM provider_keys")

    def set_wrapped_key(self, tenant_id: str, provider: str, wrapped_key: str) -> None:
        self._exec("UPDATE provider_keys SET wrapped_key=? WHERE tenant_id=? AND provider=?", (wrapped_key, tenant_id, provider))

    # ---- users, memberships, sessions, audit (Phase 4.16) ----------------------------

    def create_user(self, email: str, password_hash: str, name: str | None = None) -> str:
        uid = new_id("usr")
        self._exec("INSERT INTO users (id,email,password_hash,name,created_at) VALUES (?,?,?,?,?)",
                   (uid, email.strip().lower(), password_hash, name, now()))
        return uid

    def user_by_email(self, email: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM users WHERE email=?", (email.strip().lower(),))

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM users WHERE id=?", (user_id,))

    def set_password(self, user_id: str, password_hash: str) -> None:
        self._exec("UPDATE users SET password_hash=? WHERE id=?", (password_hash, user_id))
        self._exec("DELETE FROM sessions WHERE user_id=?", (user_id,))  # other devices must sign in again

    def set_membership(self, user_id: str, tenant_id: str, role: str) -> None:
        self._exec("DELETE FROM memberships WHERE user_id=? AND tenant_id=?", (user_id, tenant_id))
        self._exec("INSERT INTO memberships (user_id,tenant_id,role,created_at) VALUES (?,?,?,?)", (user_id, tenant_id, role, now()))

    def get_membership(self, user_id: str, tenant_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM memberships WHERE user_id=? AND tenant_id=?", (user_id, tenant_id))

    def workspaces_of(self, user_id: str) -> list[dict[str, Any]]:
        return self._all("SELECT m.tenant_id, m.role, t.name FROM memberships m JOIN tenants t ON t.id=m.tenant_id"
                         " WHERE m.user_id=? ORDER BY m.created_at", (user_id,))

    def members(self, tenant_id: str) -> list[dict[str, Any]]:
        return self._all("SELECT u.id, u.email, u.name, m.role, m.created_at, u.disabled FROM memberships m JOIN users u ON u.id=m.user_id"
                         " WHERE m.tenant_id=? ORDER BY m.created_at", (tenant_id,))

    def remove_membership(self, user_id: str, tenant_id: str) -> bool:
        self._exec("DELETE FROM sessions WHERE user_id=? AND tenant_id=?", (user_id, tenant_id))
        return self._exec("DELETE FROM memberships WHERE user_id=? AND tenant_id=?", (user_id, tenant_id)).rowcount == 1

    def owner_count(self, tenant_id: str) -> int:
        return (self._one("SELECT COUNT(*) AS n FROM memberships WHERE tenant_id=? AND role='owner'", (tenant_id,)) or {"n": 0})["n"]

    def create_session(self, user_id: str, tenant_id: str, ttl_hours: int = 12) -> str:
        token = "gs_" + secrets.token_urlsafe(32)
        exp = (datetime.now(UTC) + timedelta(hours=ttl_hours)).isoformat(timespec="seconds")
        self._exec("INSERT INTO sessions (token_hash,user_id,tenant_id,created_at,expires_at) VALUES (?,?,?,?,?)",
                   (hash_key(token), user_id, tenant_id, now(), exp))
        return token

    def session(self, token: str) -> dict[str, Any] | None:
        """The live session with the user's *current* role, or None if unknown, expired, or the user lost access."""
        row = self._one("SELECT s.user_id, s.tenant_id, s.expires_at, m.role, u.email, u.disabled FROM sessions s"
                        " JOIN memberships m ON m.user_id=s.user_id AND m.tenant_id=s.tenant_id"
                        " JOIN users u ON u.id=s.user_id WHERE s.token_hash=?", (hash_key(token),))
        if not row or row["disabled"] or row["expires_at"] < now():
            return None
        return row

    def end_session(self, token: str) -> None:
        self._exec("DELETE FROM sessions WHERE token_hash=?", (hash_key(token),))

    def add_audit(self, tenant_id: str, actor: str, action: str, target: str | None = None, detail: dict[str, Any] | None = None) -> None:
        self._exec("INSERT INTO audit_log (id,tenant_id,actor,action,target,detail,at) VALUES (?,?,?,?,?,?,?)",
                   (new_id("aud"), tenant_id, actor, action, target, json.dumps(detail or {}), now()))

    def list_audit(self, tenant_id: str, limit: int = 100, action: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT id, actor, action, target, detail, at FROM audit_log WHERE tenant_id=?", [tenant_id]
        if action:
            sql += " AND action LIKE ?"
            args.append(action + "%")
        rows = self._all(sql + " ORDER BY seq DESC LIMIT ?", (*args, min(limit, 500)))
        for r in rows:
            r["detail"] = json.loads(r["detail"] or "{}")
        return rows

    # ---- data controls (Phase 4.17) -------------------------------------------------------

    AUDIT_KEEP_DAYS = 365

    def set_data_settings(self, tenant_id: str, training_opt_in: bool | None = None, retention_days: int | None = None) -> None:
        if training_opt_in is not None:
            self._exec("UPDATE tenants SET training_opt_in=? WHERE id=?", (int(training_opt_in), tenant_id))
        if retention_days is not None:
            self._exec("UPDATE tenants SET retention_days=? WHERE id=?", (retention_days, tenant_id))

    def data_counts(self, tenant_id: str) -> dict[str, int]:
        out = {}
        for t in ("events", "holds", "labels", "proposals", "jobs", "agent_runs"):
            out[t] = (self._one(f"SELECT COUNT(*) AS n FROM {t} WHERE tenant_id=?", (tenant_id,)) or {"n": 0})["n"]
        out["approved_labels"] = (self._one("SELECT COUNT(*) AS n FROM labels WHERE tenant_id=? AND status='approved'", (tenant_id,)) or {"n": 0})["n"]
        return out

    def purge_expired(self, tenant_id: str, days: int) -> dict[str, int]:
        """Delete what is older than the retention window. Pending holds and proposals stay until someone decides them,
        and approved labels of a workspace that opted in to training stay (they are an explicit contribution)."""
        cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="seconds")
        opted = bool((self.get_tenant(tenant_id) or {}).get("training_opt_in"))
        n = {
            "events": self._exec("DELETE FROM events WHERE tenant_id=? AND created_at<?", (tenant_id, cutoff)).rowcount,
            "holds": self._exec("DELETE FROM holds WHERE tenant_id=? AND created_at<? AND status<>'pending'", (tenant_id, cutoff)).rowcount,
            "proposals": self._exec("DELETE FROM proposals WHERE tenant_id=? AND created_at<? AND status<>'pending'", (tenant_id, cutoff)).rowcount,
            "jobs": self._exec("DELETE FROM jobs WHERE tenant_id=? AND created_at<? AND status IN ('done','failed')", (tenant_id, cutoff)).rowcount,
            "agent_runs": self._exec("DELETE FROM agent_runs WHERE tenant_id=? AND created_at<? AND status IN ('done','failed')", (tenant_id, cutoff)).rowcount,
            "labels": self._exec("DELETE FROM labels WHERE tenant_id=? AND created_at<?" + ("" if not opted else " AND status<>'approved'"), (tenant_id, cutoff)).rowcount,
        }
        n["escalations"] = self._exec("DELETE FROM escalations WHERE tenant_id=? AND day<?", (tenant_id, cutoff[:10])).rowcount
        keep = (datetime.now(UTC) - timedelta(days=self.AUDIT_KEEP_DAYS)).isoformat(timespec="seconds")
        n["audit"] = self._exec("DELETE FROM audit_log WHERE tenant_id=? AND at<?", (tenant_id, keep)).rowcount
        self._exec("DELETE FROM sessions WHERE expires_at<?", (now(),))
        return n

    def purge_all(self) -> dict[str, int]:
        total: dict[str, int] = {}
        for t in self._all("SELECT id, retention_days FROM tenants"):
            for k, v in self.purge_expired(t["id"], t["retention_days"] or 90).items():
                total[k] = total.get(k, 0) + v
        return total

    def delete_tenant_data(self, tenant_id: str, everything: bool = False) -> dict[str, int]:
        """The customer's right to be forgotten. `everything` also removes keys, members, policy and the workspace itself."""
        n = {t: self._exec(f"DELETE FROM {t} WHERE tenant_id=?", (tenant_id,)).rowcount
             for t in ("events", "holds", "labels", "proposals", "jobs", "escalations", "agent_runs")}
        if everything:
            n["provider_keys"] = self._exec("DELETE FROM provider_keys WHERE tenant_id=?", (tenant_id,)).rowcount
            n["api_keys"] = self._exec("DELETE FROM api_keys WHERE tenant_id=?", (tenant_id,)).rowcount
            self._exec("DELETE FROM sessions WHERE tenant_id=?", (tenant_id,))
            n["members"] = self._exec("DELETE FROM memberships WHERE tenant_id=?", (tenant_id,)).rowcount
            self._exec("DELETE FROM users WHERE id NOT IN (SELECT user_id FROM memberships)")
            self._exec("DELETE FROM audit_log WHERE tenant_id=?", (tenant_id,))
            n["workspace"] = self._exec("DELETE FROM tenants WHERE id=?", (tenant_id,)).rowcount
        return n
