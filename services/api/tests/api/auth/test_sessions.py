"""The session cookies over HTTP (#75, ADR 0018): what a sign-in sets, a refresh that rotates
the cookie, a replayed or dead cookie, the CSRF check, sign-out, their rate limit and their
audit. Moved from the integration folder in phase 4 of docs/architecture/test-architecture.md.
The client keeps no cookie jar: each request presents the session it was given, as a browser
would."""

from __future__ import annotations

import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from skyhaul_fleet_core.models import AuditEntry, RefreshToken, Role, User
from sqlalchemy import func, select, update

from tests.client.domains.auth import CSRF_COOKIE, REFRESH_COOKIE, CookieSession, KeptSession
from tests.client.redaction import Secret
from tests.client.refusal import refused
from tests.client.transport import ApiError, StaticToken

if TYPE_CHECKING:  # the fixture's type; pytest finds the fixture by name
    from ..conftest import Skyhaul

pytestmark = pytest.mark.integration

# ADR 0018 and the contract: cookies live a week, a replay within 10 s is a race, not a theft.
WEEK_S = 604800
GRACE_S = 10
# ADR 0015: access tokens last 15 minutes.
TOKEN_TTL_S = 900
# Config's default: 30 refreshes or sign-outs a minute per address.
SESSION_LIMIT = 30
BOTH = frozenset({REFRESH_COOKIE, CSRF_COOKIE})
# The contract's LoginResponse and RefreshResponse, which allow no other field.
BODY_FIELDS = frozenset({"access_token", "token_type", "expires_in", "user", "csrf_token"})
NO_SESSION = KeptSession(Secret(""), Secret(""))


def _sign_in(skyhaul: Skyhaul, role: Role = Role.VIEWER) -> CookieSession:
    credentials = skyhaul.credentials(skyhaul.add_user(role))
    signed = skyhaul.sessions.anonymous().auth.sign_in_with_cookies(
        credentials.email, credentials.password
    )
    _register(skyhaul, signed)
    return signed


def _refresh(skyhaul: Skyhaul, kept: KeptSession) -> CookieSession:
    refreshed = skyhaul.sessions.anonymous().auth.refresh_keeping_session(kept)
    _register(skyhaul, refreshed)
    return refreshed


def _register(skyhaul: Skyhaul, session: CookieSession) -> None:
    skyhaul.redactor.register(
        session.kept.refresh_token,
        session.kept.csrf_token,
        session.result.access_token.get_secret_value(),
    )


def _with_csrf(kept: KeptSession, csrf: str) -> KeptSession:
    return KeptSession(kept.refresh_token, Secret(csrf))


def _rows(skyhaul: Skyhaul, user_id: str) -> list[RefreshToken]:
    with skyhaul.database() as db:
        statement = select(RefreshToken).where(RefreshToken.user_id == uuid.UUID(user_id))
        return list(db.scalars(statement))


def _last_audit_id(skyhaul: Skyhaul) -> int:
    with skyhaul.database() as db:
        return db.scalar(select(func.coalesce(func.max(AuditEntry.id), 0))) or 0


def _audit_since(skyhaul: Skyhaul, first_id: int) -> list[AuditEntry]:
    with skyhaul.database() as db:
        statement = select(AuditEntry).where(AuditEntry.id > first_id).order_by(AuditEntry.id)
        return list(db.scalars(statement))


def test_a_sign_in_sets_the_refresh_and_csrf_cookies_and_answers_with_the_csrf_token(
    skyhaul: Skyhaul,
) -> None:
    signed = _sign_in(skyhaul)

    csrf = signed.result.csrf_token.get_secret_value()
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", csrf)
    assert signed.kept.csrf_token.reveal() == csrf
    refresh, csrf_cookie = signed.attributes[REFRESH_COOKIE], signed.attributes[CSRF_COOKIE]
    assert {"HttpOnly", "SameSite=Strict", "Path=/api/v1/auth", "Secure"} <= refresh
    assert {"SameSite=Strict", "Path=/", "Secure"} <= csrf_cookie
    assert f"Max-Age={WEEK_S}" in refresh & csrf_cookie
    assert "HttpOnly" not in csrf_cookie
    assert signed.fields == BODY_FIELDS
    assert signed.kept.refresh_token.reveal() not in signed.body.reveal()


def test_a_refresh_answers_a_new_token_and_rotates_the_cookie_and_the_old_one_is_409(
    skyhaul: Skyhaul,
) -> None:
    first = _sign_in(skyhaul, Role.DISPATCHER)

    second = _refresh(skyhaul, first.kept)

    assert second.fields == BODY_FIELDS
    assert second.kept.refresh_token.reveal() not in second.body.reveal()
    assert second.result.user == first.result.user
    assert second.kept.refresh_token.reveal() != first.kept.refresh_token.reveal()
    assert second.kept.csrf_token.reveal() != first.kept.csrf_token.reveal()
    token = StaticToken(skyhaul.redactor.secret(second.result.access_token.get_secret_value()))
    assert skyhaul.sessions.acting_with(token).users.me().data == first.result.user
    # The old token, within the grace window: 409, and nothing issued or cleared.
    with refused(409, "refresh_superseded") as superseded:
        skyhaul.sessions.anonymous().auth.refresh(first.kept)
    assert superseded.value.issued_cookies == superseded.value.cleared_cookies == frozenset()


def test_a_replay_after_the_grace_window_revokes_every_token_of_the_session(
    skyhaul_with_clock: Skyhaul,
) -> None:
    skyhaul = skyhaul_with_clock
    assert skyhaul.clock is not None
    first = _sign_in(skyhaul)
    current = _refresh(skyhaul, first.kept)
    skyhaul.clock.advance(GRACE_S + 1)
    mark = _last_audit_id(skyhaul)
    auth = skyhaul.sessions.anonymous().auth

    with refused(401, "session_invalid"):
        auth.refresh(first.kept)

    user_id = first.result.user.id
    assert all(row.revoked_at is not None for row in _rows(skyhaul, user_id))
    with refused(401, "session_invalid"):
        auth.refresh(current.kept)
    reuse = [e for e in _audit_since(skyhaul, mark) if e.action == "auth.refresh.reuse"]
    assert [(e.outcome, str(e.actor_user_id)) for e in reuse] == [("denied", user_id)]


def test_a_missing_or_wrong_csrf_token_is_403_and_rotates_nothing(skyhaul: Skyhaul) -> None:
    signed = _sign_in(skyhaul)
    auth = skyhaul.sessions.anonymous().auth

    for csrf in ("", "x" * 43):
        with refused(403, "csrf_failed"):
            auth.refresh(_with_csrf(signed.kept, csrf))

    (row,) = _rows(skyhaul, signed.result.user.id)
    assert row.used_at is None
    _refresh(skyhaul, signed.kept)


def test_an_access_token_stops_working_when_the_apps_clock_passes_its_expiry(
    skyhaul_with_clock: Skyhaul,
) -> None:
    skyhaul = skyhaul_with_clock
    assert skyhaul.clock is not None
    refreshed = _refresh(skyhaul, _sign_in(skyhaul).kept)
    token = StaticToken(skyhaul.redactor.secret(refreshed.result.access_token.get_secret_value()))
    users = skyhaul.sessions.acting_with(token).users

    skyhaul.clock.advance(TOKEN_TTL_S - 1)
    assert users.me().status_code == 200
    skyhaul.clock.advance(1)

    response = users.me()
    assert response.status_code == 401
    assert response.error == "unauthorized"


@pytest.mark.parametrize("case", ["unknown", "expired", "revoked", "inactive", "no-cookie"])
def test_a_dead_cookie_or_an_inactive_user_is_401_and_clears_both_cookies(
    case: str, skyhaul: Skyhaul
) -> None:
    signed = _sign_in(skyhaul)
    user_id = uuid.UUID(signed.result.user.id)
    presented = {
        "unknown": KeptSession(Secret(uuid.uuid4().hex), signed.kept.csrf_token),
        "no-cookie": KeptSession(Secret(""), signed.kept.csrf_token),
    }.get(case, signed.kept)
    changes = {
        "expired": {"expires_at": datetime.now(UTC) - timedelta(seconds=1)},
        "revoked": {"revoked_at": datetime.now(UTC)},
    }
    with skyhaul.database() as db:
        if case in changes:
            db.execute(
                update(RefreshToken).where(RefreshToken.user_id == user_id).values(**changes[case])
            )
        if case == "inactive":
            db.execute(update(User).where(User.id == user_id).values(is_active=False))
        db.commit()

    with refused(401, "session_invalid") as dead:
        skyhaul.sessions.anonymous().auth.refresh(presented)

    assert dead.value.cleared_cookies == BOTH
    if case == "inactive":
        assert all(row.revoked_at is not None for row in _rows(skyhaul, str(user_id)))


def test_sign_out_revokes_the_session_clears_the_cookies_and_can_be_repeated(
    skyhaul: Skyhaul,
) -> None:
    signed = _sign_in(skyhaul)
    auth = skyhaul.sessions.anonymous().auth
    with refused(403, "csrf_failed"):
        auth.logout(_with_csrf(signed.kept, "y" * 43))
    (row,) = _rows(skyhaul, signed.result.user.id)
    assert row.revoked_at is None

    cleared = auth.logout(signed.kept)

    assert cleared == BOTH
    (row,) = _rows(skyhaul, signed.result.user.id)
    assert row.revoked_at is not None
    with refused(401, "session_invalid"):
        auth.refresh(signed.kept)
    no_cookie = KeptSession(Secret(""), signed.kept.csrf_token)
    assert [auth.logout(kept) for kept in (signed.kept, no_cookie)] == [BOTH, BOTH]


def test_refresh_and_sign_out_answer_429_after_30_calls_a_minute_from_one_address(
    skyhaul: Skyhaul,
) -> None:
    auth = skyhaul.sessions.anonymous().auth

    for _ in range(SESSION_LIMIT):
        with refused(401, "session_invalid"):
            auth.refresh(NO_SESSION)
    with refused(429, "rate_limited") as refresh_limited:
        auth.refresh(NO_SESSION)
    cleared = [auth.logout(NO_SESSION) for _ in range(SESSION_LIMIT)]

    assert cleared == [BOTH] * SESSION_LIMIT
    with refused(429, "rate_limited") as logout_limited:
        auth.logout(NO_SESSION)
    for limited in (refresh_limited, logout_limited):
        assert int(limited.value.headers["retry-after"]) > 0


def test_no_audit_entry_holds_a_token_a_csrf_token_or_a_cookie_header(skyhaul: Skyhaul) -> None:
    mark = _last_audit_id(skyhaul)
    first = _sign_in(skyhaul)
    auth = skyhaul.sessions.anonymous().auth
    with refused(403, "csrf_failed"):
        auth.refresh(_with_csrf(first.kept, "z" * 43))
    second = _refresh(skyhaul, first.kept)
    auth.logout(second.kept)
    with refused(401, "session_invalid"):
        auth.refresh(second.kept)

    entries = _audit_since(skyhaul, mark)
    assert {e.action for e in entries} >= {"auth.login", "auth.refresh", "auth.logout"}
    text = repr([(e.action, e.target_id, e.data) for e in entries])
    for kept in (first.kept, second.kept):
        assert kept.refresh_token.reveal() not in text
        assert kept.csrf_token.reveal() not in text
    assert "z" * 43 not in text
    assert REFRESH_COOKIE not in text
    assert "Cookie" not in text


def test_two_refreshes_of_one_cookie_at_once_give_one_new_session_and_one_409(
    skyhaul: Skyhaul,
) -> None:
    signed = _sign_in(skyhaul)
    auth = skyhaul.sessions.anonymous().auth
    barrier = threading.Barrier(2)

    def refresh() -> None:
        barrier.wait()
        auth.refresh(signed.kept)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(refresh) for _ in range(2)]
        failures = [future.exception(timeout=10) for future in futures]

    refusals = [failure for failure in failures if failure is not None]
    assert len(refusals) == 1
    assert [(e.status, e.code) for e in refusals if isinstance(e, ApiError)] == [
        (409, "refresh_superseded")
    ]
