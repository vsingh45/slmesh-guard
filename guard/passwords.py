"""Password hashing (argon2id) and session tokens."""
from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_ph = PasswordHasher()
_DUMMY = _ph.hash("not-a-real-password-used-to-equalise-timing")
MIN_LENGTH = 10


def check_strength(password: str) -> str | None:
    """A reason the password is too weak, or None. Length matters most; no silly composition rules."""
    if len(password) < MIN_LENGTH:
        return f"use at least {MIN_LENGTH} characters"
    if len(set(password)) < 4:
        return "that password is too repetitive"
    return None


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify(password: str, hashed: str | None) -> bool:
    """Always does one hash verification, so an unknown email takes as long as a wrong password."""
    try:
        return _ph.verify(hashed or _DUMMY, password) and hashed is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False
