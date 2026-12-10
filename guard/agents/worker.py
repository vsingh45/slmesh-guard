"""Background worker: runs queued jobs (ops scans, red-team runs) and scans every workspace on a timer.

    python -m guard.agents.worker

It shares the database with the gateway but is a separate process, so a slow job can never delay
a proxied request. It reads through AgentView and writes only proposals and job results.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time

from ..config import Settings
from ..slmesh_client import GuardBackend, LocalRulesBackend, SLMeshHTTPClient
from ..store import Store
from . import ops, redteam
from .view import AgentView

log = logging.getLogger("guard.worker")


def make_backend(settings: Settings) -> GuardBackend:
    return SLMeshHTTPClient(settings.slmesh_url, settings.slmesh_token) if settings.slmesh_url else LocalRulesBackend()


async def run_job(store: Store, backend: GuardBackend, job: dict) -> dict:
    view = AgentView(store)
    tid = job["tenant_id"]
    if job["kind"] == "ops_scan":
        return {"proposals_created": ops.scan(view, tid, include_demo=bool(job["params"].get("include_demo")))}
    if job["kind"] == "redteam":
        result = await redteam.run(backend, view.policy(tid))
        made = 0
        for fx in result["fixes"]:  # failed attacks become proposals a person can approve
            made += bool(view.add_proposal(
                tid, "redteam_fix", f"Red-team gap: {fx['sentence']}",
                f"The attack run got past the guard in {len(fx['fixes'])} case(s). Suggested rule: “{fx['sentence']}”."
                + (f" {fx['needs_edit']}" if fx.get("needs_edit") else ""),
                {"suggested_rule": fx["sentence"], "attack_ids": fx["fixes"], "job_id": job["id"], "needs_edit": fx.get("needs_edit")},
                f"rt:{fx['sentence']}"))
        result["proposals_created"] = made
        return result
    raise ValueError(f"unknown job kind {job['kind']}")


async def process_jobs(store: Store, backend: GuardBackend, limit: int = 50) -> int:
    done = 0
    while done < limit and (job := store.claim_job()):
        try:
            store.finish_job(job["id"], await run_job(store, backend, job))
        except Exception as e:  # noqa: BLE001 - a bad job must not stop the worker
            log.exception("job %s failed", job["id"])
            store.finish_job(job["id"], None, error=str(e)[:300])
        done += 1
    return done


def scan_all(store: Store) -> int:
    view = AgentView(store)
    return sum(sum(ops.scan(view, t).values()) for t in view.tenant_ids())


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = Settings.from_env()
    store = Store(settings.db_path)
    backend = make_backend(settings)
    scan_every = float(os.environ.get("AGENTS_SCAN_INTERVAL_S", "900"))
    last_scan = last_purge = 0.0
    log.info("worker started: db=%s, scan every %.0fs", store.engine.url.render_as_string(hide_password=True), scan_every)
    while True:
        await process_jobs(store, backend)
        if time.monotonic() - last_scan >= scan_every:
            n = scan_all(store)
            last_scan = time.monotonic()
            if n:
                log.info("ops scan posted %d proposals", n)
        if time.monotonic() - last_purge >= 3600:
            last_purge = time.monotonic()
            purged = store.purge_all()
            if any(purged.values()):
                log.info("retention purge removed %s", {k: v for k, v in purged.items() if v})
        await asyncio.sleep(2)


if __name__ == "__main__":
    asyncio.run(main())
