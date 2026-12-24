from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class Settings:
    db_path: str = "guard.db"            # a file, or a full URL such as postgresql://user:pw@host/db
    redis_url: str | None = None          # shared rate limiter; unset → in-process limiter (one gateway only)
    slmesh_url: str | None = None          # unset → local pattern rules (demo only)
    slmesh_token: str | None = None
    openai_base_url: str = "https://api.openai.com"
    anthropic_base_url: str = "https://api.anthropic.com"
    admin_token: str | None = None
    upstream_timeout_s: float = 120.0
    api_key_role: str = "agent"         # what an API key may do: "agent" = proxy only (recommended); "owner" = v0.x behaviour, keys can manage the workspace
    stream_mode: str = "live"            # "live" = checked token stream; "replay" = check the whole reply, then replay it

    model_admin_workspace: str | None = None  # owners of this workspace may retrain and release the model; unset → nobody

    @classmethod
    def from_env(cls) -> Settings:
        e = os.environ.get
        return cls(
            db_path=e("GUARD_DATABASE_URL") or e("GUARD_DB_PATH", "guard.db"),
            redis_url=e("REDIS_URL") or None,
            slmesh_url=e("SLMESH_URL") or None,
            slmesh_token=e("SLMESH_SERVICE_TOKEN") or None,
            openai_base_url=e("OPENAI_BASE_URL", "https://api.openai.com"),
            anthropic_base_url=e("ANTHROPIC_BASE_URL", "https://api.anthropic.com"),
            admin_token=e("GUARD_ADMIN_TOKEN") or None,
            upstream_timeout_s=float(e("UPSTREAM_TIMEOUT_S", "120")),
            stream_mode=e("GUARD_STREAM_MODE", "live"),
            api_key_role=e("GUARD_API_KEY_ROLE", "agent"),
            model_admin_workspace=e("GUARD_MODEL_ADMIN_WORKSPACE") or None,
        )
