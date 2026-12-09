"""Which model the dashboard agent talks to: the workspace's own stored provider key, nothing else.

The key is opened here, handed to the LLM client and never put into a prompt, a tool result, a run record or a log line.
"""
from __future__ import annotations

import httpx

from ..config import Settings
from ..crypto import CryptoError, KeyVault, NotConfigured, Sealed
from ..store import Store
from .llm import LLM, LLMError


def make_llm(store: Store, vault: KeyVault, settings: Settings, tenant_id: str, client: httpx.AsyncClient | None = None) -> LLM:
    row = store.get_tenant(tenant_id) or {}
    stored = {r["provider"] for r in store.list_provider_keys(tenant_id)}
    prefer = row.get("agent_provider")
    provider = prefer if prefer in stored else next((p for p in ("anthropic", "openai") if p in stored), None)
    if provider is None:
        raise LLMError("no provider key is stored for this workspace (Setup → Provider keys)")
    kr = store.get_provider_key_row(tenant_id, provider)
    assert kr is not None
    try:
        key = vault.open(Sealed(kr["ciphertext"], kr["wrapped_key"]), f"{tenant_id}:{provider}")
    except (NotConfigured, CryptoError) as e:
        raise LLMError(f"the stored {provider} key can't be opened: {e}") from e
    base = settings.anthropic_base_url if provider == "anthropic" else settings.openai_base_url
    return LLM(provider, key, row.get("agent_model") if prefer == provider else None, base, client)
