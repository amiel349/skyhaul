"""argon2id password hashes (argon2-cffi defaults: the RFC 9106 low-memory profile)."""

from __future__ import annotations

from functools import cache
from typing import Final

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()

# Hashed once for the dummy verify. check_password never reports a match against it.
DUMMY_PASSWORD: Final = "dummy password for unknown accounts"  # noqa: S105 - public on purpose


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(stored_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    return _hasher.check_needs_rehash(stored_hash)


@cache
def _dummy_hash() -> str:
    return _hasher.hash(DUMMY_PASSWORD)


def check_password(stored_hash: str | None, password: str) -> bool:
    """One argon2 verify on every path: against the stored hash, or, when there is none (an
    unknown email, a visitor), against a dummy hash for the same work, which is never a match,
    not even for ``DUMMY_PASSWORD``."""
    if stored_hash is None:
        verify_password(_dummy_hash(), password)
        return False
    return verify_password(stored_hash, password)
