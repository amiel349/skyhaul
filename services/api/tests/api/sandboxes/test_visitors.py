"""Visitor sessions over HTTP (#84, ADR 0019): a passwordless visitor user with a two-hour
session, the body the start takes, a visitor address that never signs in, the start's limits,
and visitors kept out of the user admin. Moved from the integration folder in phase 4 of
docs/architecture/test-architecture.md. The off switch, ``refresh_ttl`` and the ``ns`` claim
are unit tests (``test_visitor_units.py``); what a visitor may call is the permission
matrix's (test_permissions.py); pruning the visitors whose session is over is a CLI command
and stays in integration."""

from __future__ import annotations

import re
import secrets
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from skyhaul_api.config import Config
from skyhaul_fleet_core.models import AuditEntry, RefreshToken, Role, User
from sqlalchemy import select

from tests.client.domains.auth import REFRESH_COOKIE, KeptSession, kept_session
from tests.client.models import SessionResult, StaffRole
from tests.client.redaction import Secret
from tests.client.response import ApiResponse
from tests.client.routes import START_VISITOR_SESSION
from tests.client.transport import StaticToken

if TYPE_CHECKING:  # the fixtures' types; pytest finds the fixtures by name
    from ..conftest import Skyhaul

pytestmark = pytest.mark.integration

VISITOR_EMAIL = re.compile(r"^visitor-[0-9a-f-]{36}@visitor\.invalid$")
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


def _start_visit(
    skyhaul: Skyhaul, earlier: KeptSession | None = None
) -> ApiResponse[SessionResult]:
    visit = skyhaul.sessions.anonymous().auth.start_visitor(earlier)
    session = kept_session(visit)
    skyhaul.redactor.register(
        session.refresh_token,
        session.csrf_token,
        visit.data.access_token.get_secret_value(),
    )
    return visit


def _stored_sessions(skyhaul: Skyhaul, user_id: str) -> list[RefreshToken]:
    with skyhaul.database() as db:
        statement = select(RefreshToken).where(RefreshToken.user_id == uuid.UUID(user_id))
        return list(db.scalars(statement))


def test_a_visit_signs_in_a_new_visitor_with_a_two_hour_cookie(
    skyhaul_with_sandboxes: Skyhaul,
) -> None:
    visit = _start_visit(skyhaul_with_sandboxes)

    assert visit.status_code == HTTPStatus.CREATED
    assert visit.data.user.role == "visitor"
    assert VISITOR_EMAIL.match(visit.data.user.email)
    assert visit.data.token_type == BEARER
    assert visit.data.expires_in == 900
    session = kept_session(visit)
    same_csrf_token = session.csrf_token.reveal() == visit.data.csrf_token.get_secret_value()
    assert same_csrf_token  # compared first, so that a failure does not print the tokens
    assert {"HttpOnly", "SameSite=Strict", "Path=/api/v1/auth", f"Max-Age={VISIT_S}"} <= (
        visit.cookies[REFRESH_COOKIE].attributes
    )


def test_a_visitor_is_stored_without_a_password_and_audited(
    skyhaul_with_sandboxes: Skyhaul,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    visit = _start_visit(skyhaul)
    user_id = visit.data.user.id

    with skyhaul.database() as db:
        user = db.get_one(User, uuid.UUID(user_id))
        (audit,) = db.scalars(
            select(AuditEntry).where(
                AuditEntry.action == "auth.visitor", AuditEntry.actor_user_id == user.id
            )
        )
    assert (user.role, user.password_hash) == (Role.VISITOR, None)
    (stored,) = _stored_sessions(skyhaul, user_id)
    assert stored.expires_at - stored.issued_at == timedelta(seconds=VISIT_S)
    assert audit.outcome == "success"
    refresh_token_logged = kept_session(visit).refresh_token.reveal() in repr(audit.data)
    assert not refresh_token_logged


def test_a_visitors_token_works_and_the_visit_can_be_refreshed(
    skyhaul_with_sandboxes: Skyhaul,
) -> None:
    skyhaul = skyhaul_with_sandboxes
    visit = _start_visit(skyhaul)
    token = skyhaul.redactor.secret(visit.data.access_token.get_secret_value())

    me = skyhaul.sessions.acting_with(StaticToken(token)).users.me()
    refreshed = skyhaul.sessions.anonymous().auth.refresh(kept_session(visit))

    assert me.data.role == "visitor"
    assert refreshed.status_code == HTTPStatus.OK
    assert refreshed.data.user.id == visit.data.user.id


def test_a_visit_ends_the_session_the_browser_still_holds(skyhaul_with_sandboxes: Skyhaul) -> None:
    skyhaul = skyhaul_with_sandboxes
    staff = skyhaul.credentials(skyhaul.add_user(Role.VIEWER))
    login = skyhaul.sessions.anonymous().auth.login(staff.email, staff.password)
    earlier = kept_session(login)
    skyhaul.redactor.register(earlier.refresh_token, earlier.csrf_token)

    _start_visit(skyhaul, earlier)

    (stored,) = _stored_sessions(skyhaul, login.data.user.id)
    assert stored.revoked_at is not None


@pytest.mark.parametrize(
    ("raw", "content_type", "status"),
    [
        pytest.param(None, "application/json", HTTPStatus.UNSUPPORTED_MEDIA_TYPE, id="no body"),
        pytest.param(
            b"x=1",
            "application/x-www-form-urlencoded",
            HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
            id="a form",
        ),
        pytest.param(b"{}", "text/plain", HTTPStatus.UNSUPPORTED_MEDIA_TYPE, id="plain text"),
        pytest.param(
            b'{"role": "admin"}', "application/json", HTTPStatus.UNPROCESSABLE_ENTITY, id="a field"
        ),
        pytest.param(b"[]", "application/json", HTTPStatus.UNPROCESSABLE_ENTITY, id="an array"),
        pytest.param(b"{", "application/json", HTTPStatus.BAD_REQUEST, id="broken json"),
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
    visitor = _start_visit(skyhaul).data.user
    auth = skyhaul.sessions.anonymous().auth

    as_visitor = auth.login(visitor.email, skyhaul.redactor.secret("any-password-1"))
    unknown = auth.login("nobody-at-all@example.com", skyhaul.redactor.secret("any-password-2"))

    assert as_visitor.status_code == unknown.status_code == HTTPStatus.UNAUTHORIZED
    assert as_visitor.error == unknown.error == "invalid_credentials"
    assert as_visitor.detail == unknown.detail
    assert as_visitor.cookies == {}


def test_visits_are_limited_to_5_a_minute_per_address(skyhaul_with_sandboxes: Skyhaul) -> None:
    auth = skyhaul_with_sandboxes.sessions.anonymous().auth
    for _ in range(PER_MINUTE):
        assert auth.start_visitor().status_code == HTTPStatus.CREATED

    limited = auth.start_visitor()

    assert limited.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert limited.error == "rate_limited"
    assert int(limited.headers["retry-after"]) > 0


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

    assert first == [HTTPStatus.CREATED] * PER_MINUTE + [HTTPStatus.TOO_MANY_REQUESTS]
    assert other == HTTPStatus.CREATED


def test_visits_are_limited_to_30_a_day_per_address(
    skyhaul_on: Callable[[Config], AbstractContextManager[Skyhaul]],
    sandbox_config: Callable[..., Config],
) -> None:
    # The minute limit is raised so that the day's is reached within one minute.
    with skyhaul_on(sandbox_config(visitor_limit_per_ip=PER_DAY + 1)) as skyhaul:
        auth = skyhaul.sessions.anonymous().auth
        for _ in range(PER_DAY):
            assert auth.start_visitor().status_code == HTTPStatus.CREATED

        limited = auth.start_visitor()

        assert limited.status_code == HTTPStatus.TOO_MANY_REQUESTS
        assert limited.error == "visitor_daily_limit"
    assert int(limited.headers["retry-after"]) > 60


def test_the_user_admin_lists_and_changes_staff_only(skyhaul_with_sandboxes: Skyhaul) -> None:
    skyhaul = skyhaul_with_sandboxes
    admin = skyhaul.actor(Role.ADMIN)
    visitor_id = _start_visit(skyhaul).data.user.id

    listed: set[str] = set()
    page = admin.api.users.list(limit=200).data
    listed |= {user.id for user in page.items}
    while page.next_cursor:
        page = admin.api.users.list(limit=200, cursor=page.next_cursor).data
        listed |= {user.id for user in page.items}

    assert admin.user.id in listed
    assert visitor_id not in listed
    promoted = admin.api.users.update(visitor_id, role=StaffRole.ADMIN)
    assert promoted.status_code == HTTPStatus.NOT_FOUND
    assert promoted.error == "not_found"
    deactivated = admin.api.users.deactivate(visitor_id)
    assert deactivated.status_code == HTTPStatus.NOT_FOUND
    assert deactivated.error == "not_found"
    with skyhaul.database() as db:
        stored = db.get_one(User, uuid.UUID(visitor_id))
    assert (stored.role, stored.is_active) == (Role.VISITOR, True)
