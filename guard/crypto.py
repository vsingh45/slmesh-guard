"""Envelope encryption for customers' model-provider keys.

Each secret gets its own random data key (Fernet: AES-128-CBC + HMAC-SHA256). The data key is stored only
after being wrapped by the *master key*, which lives outside the database: in the GUARD_MASTER_KEY environment
variable today, or in a cloud KMS by swapping `Wrapper` (the gateway only calls wrap/unwrap). So a database leak
alone yields nothing usable, and rotating the master key re-wraps small data keys without touching the secrets.

Plaintext keys are never logged, never returned by the API (only the last 4 characters) and never written to disk.
Without a master key, storing a key is refused. There is no plaintext fallback.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

from cryptography.fernet import Fernet, InvalidToken, MultiFernet


class CryptoError(Exception):
    pass


class NotConfigured(CryptoError):
    pass


class Wrapper(Protocol):
    def wrap(self, data_key: bytes) -> bytes: ...
    def unwrap(self, wrapped: bytes) -> bytes: ...


class EnvWrapper:
    """Master key(s) from the environment. GUARD_MASTER_KEY is active; GUARD_MASTER_KEY_OLD (comma-separated)
    are retired keys that can still unwrap during a rotation."""

    def __init__(self, active: str, retired: list[str] | None = None) -> None:
        try:
            self._f = MultiFernet([Fernet(k.encode()) for k in [active, *(retired or [])]])
        except (ValueError, TypeError) as e:
            raise CryptoError("GUARD_MASTER_KEY is not a valid Fernet key (see `python -m guard.admin gen-master-key`)") from e

    def wrap(self, data_key: bytes) -> bytes:
        return self._f.encrypt(data_key)

    def unwrap(self, wrapped: bytes) -> bytes:
        try:
            return self._f.decrypt(wrapped)
        except InvalidToken as e:
            raise CryptoError("stored key can't be unwrapped with the current master key(s)") from e

    def rewrap(self, wrapped: bytes) -> bytes:
        return self._f.rotate(wrapped)


@dataclass
class Sealed:
    ciphertext: str
    wrapped_key: str


class KeyVault:
    def __init__(self, wrapper: Wrapper | None) -> None:
        self._w = wrapper

    @classmethod
    def from_env(cls) -> "KeyVault":
        active = os.environ.get("GUARD_MASTER_KEY")
        if not active:
            return cls(None)
        old = [k.strip() for k in os.environ.get("GUARD_MASTER_KEY_OLD", "").split(",") if k.strip()]
        return cls(EnvWrapper(active, old))

    @property
    def configured(self) -> bool:
        return self._w is not None

    def seal(self, secret: str, context: str) -> Sealed:
        """`context` (tenant:provider) is bound into the ciphertext, so a row copied to another tenant won't decrypt."""
        if self._w is None:
            raise NotConfigured("no master key configured (set GUARD_MASTER_KEY), so provider keys can't be stored")
        data_key = Fernet.generate_key()
        token = Fernet(data_key).encrypt(f"{context}\n{secret}".encode())
        return Sealed(token.decode(), self._w.wrap(data_key).decode())

    def open(self, sealed: Sealed, context: str) -> str:
        if self._w is None:
            raise NotConfigured("no master key configured")
        try:
            plain = Fernet(self._w.unwrap(sealed.wrapped_key.encode())).decrypt(sealed.ciphertext.encode()).decode()
        except InvalidToken as e:
            raise CryptoError("stored key is damaged") from e
        ctx, _, secret = plain.partition("\n")
        if ctx != context:
            raise CryptoError("stored key belongs to a different workspace or provider")
        return secret

    def rewrap(self, wrapped_key: str) -> str:
        if not isinstance(self._w, EnvWrapper):
            raise NotConfigured("rotation needs the environment master key")
        return self._w.rewrap(wrapped_key.encode()).decode()


def generate_master_key() -> str:
    return Fernet.generate_key().decode()
