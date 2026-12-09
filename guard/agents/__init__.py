"""Agentic helpers (Phase 3). They run off the live request path and can only *propose*.

Rules that hold for everything in this package:
  * They talk to the database through `AgentView`, which has no method that changes a policy,
    decides a hold, reviews or exports a label, or touches keys. A test pins that list.
  * Nothing here is imported by the proxy code (`guard.pipeline`, the adapters). A test pins that too.
  * A proposal changes nothing until a person approves it in the dashboard (`/v1/inbox/{id}/approve`).
"""
