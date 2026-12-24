"""Visitor sessions over HTTP (#84, ADR 0019): a passwordless visitor user with a two-hour
session, the body the start takes, a visitor address that never signs in, the start's limits,
and visitors kept out of the user admin. Moved from the integration folder in phase 4 of
docs/architecture/test-architecture.md. The off switch, ``refresh_ttl`` and the ``ns`` claim
are unit tests (``test_visitor_units.py``); what a visitor may call is the permission
matrix's (test_permissions.py); pruning the visitors whose session is over is a CLI command
and stays in integration."""

from __future__ import annotations

import json
import re
import secrets
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from skyhaul_api.config import Config
from skyhaul_fleet_core.models import AuditEntry, RefreshToken, Role, User
from sqlalchemy import select

from tests.client.domains.auth import REFRESH_COOKIE, CookieSession
from tests.client.models import StaffRole
from tests.client.redaction import Secret
from tests.client.refusal import refused
from tests.client.routes import START_VISITOR_SESSION
from tests.client.transport import StaticToken

if TYPE_CHECKING:  # the fixtures' types; pytest finds the fixtures by name
    from ..conftest import Skyhaul

pytestmark = pytest.mark.integration

VISITOR_EMAIL = re.compile(r"^visitor-[0-9a-f-]{36}@visitor\.invalid$")
# The contract's LoginResponse, which allows no other field.
BODY_FIELDS = frozenset({"access_token", "token_type", "expires_in", "user", "csrf_token"})
BEARER = "Bearer"
# ADR 0019 and Config's defaults: a visit lasts two hours; 5 starts a minute and 30 a day per
# address.
VISIT_S = 7200
PER_MINUTE = 5
PER_DAY = 30
# The headers nginx sets behind the demo's edge (ADR 0027), and two documentation addresses.
EDGE_HEADER = "X-Skyhaul-Edge"
CLIENT_IP_HEADER = "X-Skyhaul-Client-IP"
FIRST_ADDRESS, OTHER_ADDRESS = "203.0.113.7", "203.0.113.8"


def _start(skyhaul: Skyhaul) -> CookieSession:
    visit = skyhaul.sessions.anonymous().auth.start_visitor_with_cookies()
    skyhaul.redactor.register(
        visit.kept.refresh_token,
        visit.kept.csrf_token,
        visit.result.access_token.get_secret_value(),
    )
    return visit


def test_a_visit_is_a_passwordless_visitor_user_with_a_two_hour_session(
    skyhaul_with_sandboxes: Skyhaul,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    auth = skyhaul.sessions.anonymous().auth
    # A session the browser still holds (planted, or earlier) is ended first, as on login.
    staff = skyhaul.credentials(skyhaul.add_user(Role.VIEWER))
    planted = auth.sign_in_with_cookies(staff.email, staff.password)
    skyhaul.redactor.register(planted.kept.refresh_token, planted.kept.csrf_token)

    visit = auth.start_visitor_with_cookies(planted.kept)
    skyhaul.redactor.register(visit.kept.refresh_token, visit.kept.csrf_token)

    result = visit.result
    assert visit.fields == BODY_FIELDS
    assert json.loads(visit.body.reveal())["token_type"] == BEARER
    assert (result.user.role, result.expires_in) == ("visitor", 900)
    assert VISITOR_EMAIL.match(result.user.email)
    assert {"HttpOnly", "SameSite=Strict", "Path=/api/v1/auth", f"Max-Age={VISIT_S}"} <= (
        visit.attributes[REFRESH_COOKIE]
    )
    assert visit.kept.csrf_token.reveal() == result.csrf_token.get_secret_value()
    user_id = uuid.UUID(result.user.id)
    with skyhaul.database() as db:
        user = db.get_one(User, user_id)
        (family,) = db.scalars(select(RefreshToken).where(RefreshToken.user_id == user_id))
        staff_rows = list(
            db.scalars(
                select(RefreshToken).where(
                    RefreshToken.user_id == uuid.UUID(planted.result.user.id)
                )
            )
        )
        (audit,) = db.scalars(
            select(AuditEntry).where(
                AuditEntry.action == "auth.visitor", AuditEntry.actor_user_id == user_id
            )
        )
    assert (user.role, user.password_hash) == (Role.VISITOR, None)
    assert family.expires_at - family.issued_at == timedelta(seconds=VISIT_S)
    assert all(row.revoked_at is not None for row in staff_rows)
    assert audit.outcome == "success"
    assert visit.kept.refresh_token.reveal() not in repr(audit.data)
    refreshed = auth.refresh_keeping_session(visit.kept)
    assert refreshed.result.user.id == result.user.id
    token = StaticToken(skyhaul.redactor.secret(result.access_token.get_secret_value()))
    assert skyhaul.sessions.acting_with(token).users.me().data.role == "visitor"


@pytest.mark.parametrize(
    ("raw", "content_type", "status"),
    [
        pytest.param(None, "application/json", 415, id="no body"),
        pytest.param(b"x=1", "application/x-www-form-urlencoded", 415, id="a form"),
        pytest.param(b"{}", "text/plain", 415, id="plain text"),
        pytest.param(b'{"role": "admin"}', "application/json", 422, id="a field"),
        pytest.param(b"[]", "application/json", 422, id="an array"),
        pytest.param(b"{", "application/json", 400, id="broken json"),
    ],
)
def test_the_start_takes_the_empty_json_object_and_nothing_else(
    skyhaul_with_sandboxes: Skyhaul, raw: bytes | None, content_type: str, status: int
) -> None:
    anonymous = skyhaul_with_sandboxes.sessions.anonymous()

    answer = anonymous.call(START_VISITOR_SESSION, raw=raw, content_type=content_type)

    assert answer.status == status
    assert answer.issued_cookies == frozenset()


def test_a_visitor_address_never_signs_in_and_fails_like_an_unknown_email(
    skyhaul_with_sandboxes: Skyhaul,
) -> None:
    """Same work as an unknown email, so the same timing: test_login_units.py."""
    skyhaul = skyhaul_with_sandboxes
    visitor = _start(skyhaul).result.user
    auth = skyhaul.sessions.anonymous().auth

    with refused(401, "invalid_credentials") as as_visitor:
        auth.login(visitor.email, skyhaul.redactor.secret("any-password-1"))
    with refused(401, "invalid_credentials") as unknown:
        auth.login("nobody-at-all@example.com", skyhaul.redactor.secret("any-password-2"))

    assert as_visitor.value.detail == unknown.value.detail
    assert as_visitor.value.issued_cookies == frozenset()


def test_visits_are_limited_to_5_a_minute_per_address(skyhaul_with_sandboxes: Skyhaul) -> None:
    auth = skyhaul_with_sandboxes.sessions.anonymous().auth
    for _ in range(PER_MINUTE):
        auth.start_visitor()

    with refused(429, "rate_limited") as limited:
        auth.start_visitor()

    assert int(limited.value.headers["retry-after"]) > 0


def test_one_address_at_its_limit_leaves_another_address_its_own(
    skyhaul_on: Callable[[Config], AbstractContextManager[Skyhaul]],
    sandbox_config: Callable[..., Config],
) -> None:
    # Behind the demo's edge (ADR 0027) the address is the one nginx vouches for with its
    # secret, so one test can be two visitors.
    edge = secrets.token_urlsafe(32)
    with skyhaul_on(sandbox_config(trusted_edge=True, edge_token=edge)) as skyhaul:
        anonymous = skyhaul.sessions.anonymous()

        def start_from(address: str) -> int:
            headers = {
                EDGE_HEADER: skyhaul.redactor.secret(edge),
                CLIENT_IP_HEADER: Secret(address),
            }
            answer = anonymous.call(START_VISITOR_SESSION, raw=b"{}", secret_headers=headers)
            return answer.status

        first = [start_from(FIRST_ADDRESS) for _ in range(PER_MINUTE + 1)]
        other = start_from(OTHER_ADDRESS)

    assert first == [201] * PER_MINUTE + [429]
    assert other == 201


def test_visits_are_limited_to_30_a_day_per_address(
    skyhaul_on: Callable[[Config], AbstractContextManager[Skyhaul]],
    sandbox_config: Callable[..., Config],
) -> None:
    # The minute limit is raised so that the day's is reached within one minute.
    with skyhaul_on(sandbox_config(visitor_limit_per_ip=PER_DAY + 1)) as skyhaul:
        auth = skyhaul.sessions.anonymous().auth
        for _ in range(PER_DAY):
            auth.start_visitor()

        with refused(429, "visitor_daily_limit") as limited:
            auth.start_visitor()

    assert int(limited.value.headers["retry-after"]) > 60


def test_the_user_admin_lists_and_changes_staff_only(skyhaul_with_sandboxes: Skyhaul) -> None:
    skyhaul = skyhaul_with_sandboxes
    admin = skyhaul.actor(Role.ADMIN)
    visitor_id = _start(skyhaul).result.user.id

    listed: set[str] = set()
    page = admin.api.users.list(limit=200).data
    listed |= {user.id for user in page.items}
    while page.next_cursor:
        page = admin.api.users.list(limit=200, cursor=page.next_cursor).data
        listed |= {user.id for user in page.items}

    assert admin.user.id in listed
    assert visitor_id not in listed
    promoted = admin.api.users.update(visitor_id, role=StaffRole.ADMIN)
    assert promoted.status_code == 404
    assert promoted.error == "not_found"
    deactivated = admin.api.users.deactivate(visitor_id)
    assert deactivated.status_code == 404
    assert deactivated.error == "not_found"
    with skyhaul.database() as db:
        stored = db.get_one(User, uuid.UUID(visitor_id))
    assert (stored.role, stored.is_active) == (Role.VISITOR, True)
