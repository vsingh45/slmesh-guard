from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class Settings:
    db_path: str = "guard.db"
    slmesh_url: str | None = None          # unset → local pattern rules (demo only)
    slmesh_token: str | None = None
    openai_base_url: str = "https://api.openai.com"
    anthropic_base_url: str = "https://api.anthropic.com"
    admin_token: str | None = None
    upstream_timeout_s: float = 120.0

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ.get
        return cls(
            db_path=e("GUARD_DB_PATH", "guard.db"),
            slmesh_url=e("SLMESH_URL") or None,
            slmesh_token=e("SLMESH_SERVICE_TOKEN") or None,
            openai_base_url=e("OPENAI_BASE_URL", "https://api.openai.com"),
            anthropic_base_url=e("ANTHROPIC_BASE_URL", "https://api.anthropic.com"),
            admin_token=e("GUARD_ADMIN_TOKEN") or None,
            upstream_timeout_s=float(e("UPSTREAM_TIMEOUT_S", "120")),
        )
