"""Command line admin: create workspaces and keys without the HTTP admin API.

    python -m guard.admin create-tenant "Acme Support" --policy policies/example-acme.yaml --openai-key-env ACME_OPENAI_KEY
    python -m guard.admin new-key ten_1234
    python -m guard.admin revoke-key sg_AbCdEfG
    python -m guard.admin gen-master-key          # prints a new GUARD_MASTER_KEY
    python -m guard.admin rotate-master-key
"""
from __future__ import annotations

import argparse
from pathlib import Path

from .config import Settings
from .policy import Policy
from .store import Store


def main() -> None:
    p = argparse.ArgumentParser(prog="guard.admin")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-tenant")
    c.add_argument("name")
    c.add_argument("--policy")
    c.add_argument("--openai-key-env")
    c.add_argument("--anthropic-key-env")
    c.add_argument("--training-opt-in", action="store_true")
    c.add_argument("--owner-email")
    c.add_argument("--owner-password", help="omit to be asked (recommended; keeps it out of shell history)")
    k = sub.add_parser("new-key")
    k.add_argument("tenant_id")
    r = sub.add_parser("revoke-key")
    r.add_argument("prefix")
    sub.add_parser("gen-master-key")
    sub.add_parser("rotate-master-key")
    a = p.parse_args()
    if a.cmd == "gen-master-key":
        from .crypto import generate_master_key
        print(generate_master_key())
        return

    store = Store(Settings.from_env().db_path)
    if a.cmd == "create-tenant":
        policy = Path(a.policy).read_text() if a.policy else ""
        if policy:
            Policy.from_yaml(policy)
        tid = store.create_tenant(a.name, policy, a.openai_key_env, a.anthropic_key_env, a.training_opt_in)
        if a.owner_email:
            import getpass

            from . import passwords
            pw = a.owner_password or getpass.getpass("Owner password: ")
            if (why := passwords.check_strength(pw)):
                raise SystemExit(f"password: {why}")
            user = store.user_by_email(a.owner_email)
            store.set_membership(user["id"] if user else store.create_user(a.owner_email, passwords.hash_password(pw)), tid, "owner")
            print(f"owner:     {a.owner_email}")
        print(f"tenant_id: {tid}\napi_key:   {store.create_api_key(tid)}   (shown once, store it safely)")
    elif a.cmd == "new-key":
        print(store.create_api_key(a.tenant_id))
    elif a.cmd == "rotate-master-key":
        # Put the new key in GUARD_MASTER_KEY and the old one in GUARD_MASTER_KEY_OLD, then run this once.
        from .crypto import KeyVault
        vault = KeyVault.from_env()
        rows = store.all_provider_key_rows()
        for row in rows:
            store.set_wrapped_key(row["tenant_id"], row["provider"], vault.rewrap(row["wrapped_key"]))
        print(f"re-wrapped {len(rows)} key(s); you can now remove GUARD_MASTER_KEY_OLD")
    else:
        store.revoke_key(a.prefix)
        print("revoked")


if __name__ == "__main__":
    main()
