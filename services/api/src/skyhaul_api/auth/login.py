"""Whether an email and password sign in, with the same hashing work on every path."""

from __future__ import annotations

from collections.abc import Callable

from skyhaul_fleet_core.models import Role, User

from skyhaul_api.auth.passwords import check_password

PasswordCheck = Callable[[str | None, str], bool]


def refusal(user: User | None, password: str, check: PasswordCheck = check_password) -> str:
    """Why a login as ``user`` (``None`` for an unknown email) with ``password`` is refused,
    or ``""`` when it signs in. ``check`` runs exactly once whatever the outcome, so an unknown
    email, a visitor (who never has a password) and a wrong password cost the same work and
    take the same time."""
    stored = None if user is None or user.role is Role.VISITOR else user.password_hash
    matched = check(stored, password)
    if user is None:
        return "unknown_email"
    if stored is None:
        return "visitor"
    if not matched:
        return "wrong_password"
    if not user.is_active:
        return "inactive"
    return ""
