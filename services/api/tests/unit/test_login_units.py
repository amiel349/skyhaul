"""The login decision without a database or a request (#25): one password check on every path,
so an unknown email, a visitor and a wrong password cost the same work and take the same time;
and the body schema refuses an empty or over-limit password (that ``login()`` loads the body
before it checks a password is the route's order, which no test proves).

These replaced the patches of ``verify_password`` and ``verify_dummy`` in the integration tests
(phase 3 of docs/architecture/test-architecture.md). The HTTP answers stay there."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

import pytest
from skyhaul_api.auth.login import refusal
from skyhaul_api.auth.passwords import DUMMY_PASSWORD, check_password, hash_password
from skyhaul_api.users.schemas import PASSWORD_MAX, LoginSchema
from skyhaul_fleet_core.models import Role, User

RIGHT = "right password"
STORED = hash_password(RIGHT)


@dataclass
class CountingCheck:
    """The real password check, which also lists what it was asked to verify."""

    calls: list[tuple[str | None, str]] = field(default_factory=list)

    def __call__(self, stored_hash: str | None, password: str) -> bool:
        self.calls.append((stored_hash, password))
        return check_password(stored_hash, password)


def _staff(*, active: bool = True) -> User:
    return User(
        id=uuid.uuid4(),
        email="staff@example.com",
        password_hash=STORED,
        role=Role.DISPATCHER,
        is_active=active,
    )


def _visitor() -> User:
    return User(id=uuid.uuid4(), email="v@visitor.invalid", password_hash=None, role=Role.VISITOR)


@pytest.mark.parametrize(
    ("user", "password", "reason", "checked_against"),
    [
        pytest.param(None, "whatever-x", "unknown_email", None, id="unknown email"),
        pytest.param(_visitor(), "any-password", "visitor", None, id="visitor"),
        pytest.param(_staff(), "not-the-password", "wrong_password", STORED, id="wrong password"),
        pytest.param(_staff(active=False), "nope", "wrong_password", STORED, id="inactive, wrong"),
        pytest.param(_staff(active=False), RIGHT, "inactive", STORED, id="inactive, right"),
        pytest.param(_staff(), RIGHT, "", STORED, id="signs in"),
    ],
)
def test_every_login_runs_the_password_check_exactly_once(
    user: User | None, password: str, reason: str, checked_against: str | None
) -> None:
    check = CountingCheck()
    assert refusal(user, password, check) == reason
    assert check.calls == [(checked_against, password)]


def test_a_visitor_with_a_stored_hash_is_still_checked_against_the_dummy() -> None:
    """The database refuses this row (password_or_visitor); the login does not rely on it."""
    visitor = _visitor()
    visitor.password_hash = STORED
    check = CountingCheck()
    assert refusal(visitor, RIGHT, check) == "visitor"
    assert check.calls == [(None, RIGHT)]


def test_the_dummy_hash_never_matches_not_even_its_own_password() -> None:
    assert not check_password(None, DUMMY_PASSWORD)
    assert refusal(None, DUMMY_PASSWORD) == "unknown_email"
    assert refusal(_visitor(), DUMMY_PASSWORD) == "visitor"


@pytest.mark.parametrize("password", ["", "x" * (PASSWORD_MAX + 1)])
def test_a_password_out_of_bounds_is_refused_by_the_body_schema(password: str) -> None:
    """The schema's part only: the route's order (body first) is not proven here."""
    errors = LoginSchema().validate({"email": "staff@example.com", "password": password})
    assert list(errors) == ["password"]


def test_a_password_at_the_limit_passes_the_body_schema() -> None:
    errors = LoginSchema().validate({"email": "staff@example.com", "password": "x" * PASSWORD_MAX})
    assert errors == {}
