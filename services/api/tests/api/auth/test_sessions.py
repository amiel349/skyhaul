"""The session cookies over HTTP (#75, ADR 0018): what a sign-in sets, a refresh that rotates
the cookie, a replayed or dead cookie, the CSRF check, sign-out, their rate limit and their
audit. Moved from the integration folder in phase 4 of docs/architecture/test-architecture.md.
The client keeps no cookie jar: each request presents the session it was given, as a browser
would."""

from __future__ import annotations

import logging
import re
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http import HTTPStatus

import pytest
from api_environment.skyhaul import Skyhaul, SkyhaulWithClock
from skyhaul_fleet_core.models import RefreshToken, Role
from sqlalchemy import update

from tests.client.domains.auth import CSRF_COOKIE, REFRESH_COOKIE, KeptSession, kept_session
from tests.client.models import SessionResult
from tests.client.redaction import Secret
from tests.client.response import ApiResponse
from tests.client.transport import StaticToken

pytestmark = pytest.mark.integration

# ADR 0018 and the contract: cookies live a week, a replay within 10 s is a race, not a theft.
WEEK_S = 604800
GRACE_S = 10
DAY_S = 86400
# ADR 0015: access tokens last 15 minutes.
TOKEN_TTL_S = 900
# Config's default: 30 refreshes or sign-outs a minute per address.
SESSION_LIMIT = 30
NO_SESSION = KeptSession(Secret(""), Secret(""))
CLIENT_LOGGERS = ("httpx", "httpcore")


def _sign_in_new_user(skyhaul: Skyhaul, role: Role = Role.VIEWER) -> ApiResponse[SessionResult]:
    credentials = skyhaul.seed.add_user(role)
    response = skyhaul.sessions.anonymous().auth.login(credentials.email, credentials.password)
    _hide_from_reports(skyhaul, response)
    return response


def _refresh(skyhaul: Skyhaul, session: KeptSession) -> ApiResponse[SessionResult]:
    """A refresh that must succeed."""
    response = skyhaul.sessions.anonymous().auth.refresh(session)
    assert response.status_code == HTTPStatus.OK
    _hide_from_reports(skyhaul, response)
    return response


def _hide_from_reports(skyhaul: Skyhaul, response: ApiResponse[SessionResult]) -> None:
    session = kept_session(response)
    skyhaul.redactor.register(
        session.refresh_token,
        session.csrf_token,
        response.data.access_token.get_secret_value(),
    )


def _revealed_body(response: ApiResponse[SessionResult]) -> str:
    """Every value of the body, the secret ones too."""
    data = response.data
    tokens = data.access_token.get_secret_value(), data.csrf_token.get_secret_value()
    return f"{data.model_dump_json()} {tokens}"


def _set_to_a_second_ago(skyhaul: Skyhaul, user_id: str, column: str) -> None:
    """Set a time of the user's stored sessions (``expires_at``, ``revoked_at``) to the past."""
    a_second_ago = datetime.now(UTC) - timedelta(seconds=1)
    with skyhaul.db.session() as db:
        of_the_user = update(RefreshToken).where(RefreshToken.user_id == uuid.UUID(user_id))
        db.execute(of_the_user.values({column: a_second_ago}))
        db.commit()


def _with_csrf(session: KeptSession, csrf: str) -> KeptSession:
    return KeptSession(session.refresh_token, Secret(csrf))


def test_a_sign_in_sets_the_refresh_and_csrf_cookies(skyhaul: Skyhaul) -> None:
    response = _sign_in_new_user(skyhaul)

    assert response.status_code == HTTPStatus.OK
    refresh, csrf = response.cookies[REFRESH_COOKIE], response.cookies[CSRF_COOKIE]
    assert {"HttpOnly", "SameSite=Strict", "Path=/api/v1/auth", "Secure"} <= refresh.attributes
    assert {"SameSite=Strict", "Path=/", "Secure"} <= csrf.attributes
    assert "HttpOnly" not in csrf.attributes  # the page reads it and sends it back
    assert f"Max-Age={WEEK_S}" in refresh.attributes & csrf.attributes


def test_a_sign_in_answers_with_the_csrf_token_and_never_with_the_refresh_token(
    skyhaul: Skyhaul,
) -> None:
    response = _sign_in_new_user(skyhaul)

    session = kept_session(response)
    csrf = response.data.csrf_token.get_secret_value()
    # Compared before the assert, so that a failure does not print the tokens.
    well_formed = re.fullmatch(r"[A-Za-z0-9_-]{43}", csrf) is not None
    same_as_cookie = session.csrf_token.reveal() == csrf
    refresh_token_in_body = session.refresh_token.reveal() in _revealed_body(response)
    assert well_formed
    assert same_as_cookie
    assert not refresh_token_in_body


def test_a_refresh_gives_a_working_token_and_new_cookies(skyhaul: Skyhaul) -> None:
    login = _sign_in_new_user(skyhaul, Role.DISPATCHER)

    refreshed = _refresh(skyhaul, kept_session(login))

    old, new = kept_session(login), kept_session(refreshed)
    same_refresh_token = new.refresh_token.reveal() == old.refresh_token.reveal()
    same_csrf_token = new.csrf_token.reveal() == old.csrf_token.reveal()
    refresh_token_in_body = new.refresh_token.reveal() in _revealed_body(refreshed)
    assert not same_refresh_token
    assert not same_csrf_token
    assert not refresh_token_in_body
    assert refreshed.data.user == login.data.user
    token = StaticToken(Secret(refreshed.data.access_token.get_secret_value()))
    assert skyhaul.sessions.acting_with(token).users.me().data == login.data.user


def test_a_refresh_keeps_the_sign_ins_expiry_so_refreshing_never_stretches_a_session(
    skyhaul_with_clock: SkyhaulWithClock,
) -> None:
    skyhaul = skyhaul_with_clock
    login = _sign_in_new_user(skyhaul)
    skyhaul.clock.advance(DAY_S)

    refreshed = _refresh(skyhaul, kept_session(login))

    # A week from the sign-in, so six days are left: a sliding expiry would give a week again.
    assert f"Max-Age={WEEK_S - DAY_S}" in refreshed.cookies[REFRESH_COOKIE].attributes
    stored = skyhaul.db.stored_sessions(login.data.user.id)
    assert len({row.expires_at for row in stored}) == 1


def test_a_sign_in_ends_the_session_the_browser_still_holds(skyhaul: Skyhaul) -> None:
    planted = _sign_in_new_user(skyhaul)  # say, a cookie someone else set in this browser
    credentials = skyhaul.seed.add_user(Role.VIEWER)

    login = skyhaul.sessions.anonymous().auth.login(
        credentials.email, credentials.password, earlier=kept_session(planted)
    )

    assert login.status_code == HTTPStatus.OK
    _hide_from_reports(skyhaul, login)
    (stored,) = skyhaul.db.stored_sessions(planted.data.user.id)
    assert stored.revoked_at is not None


def test_a_refresh_token_used_twice_within_the_grace_window_is_409(skyhaul: Skyhaul) -> None:
    anonymous = skyhaul.anonymous_api
    session = kept_session(_sign_in_new_user(skyhaul))
    _refresh(skyhaul, session)

    response = anonymous.auth.refresh(session)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.error == "refresh_superseded"
    assert response.cookies == {}
    assert response.cleared_cookies == frozenset()


def test_a_replay_after_the_grace_window_revokes_every_token_of_the_session(
    skyhaul_with_clock: SkyhaulWithClock,
) -> None:
    skyhaul = skyhaul_with_clock
    login = _sign_in_new_user(skyhaul)
    user_id = login.data.user.id
    stolen = kept_session(login)
    current = kept_session(_refresh(skyhaul, stolen))
    skyhaul.clock.advance(GRACE_S + 1)
    first_id = skyhaul.db.last_audit_id()
    anonymous = skyhaul.sessions.anonymous()

    replay = anonymous.auth.refresh(stolen)

    assert replay.status_code == HTTPStatus.UNAUTHORIZED
    assert replay.error == "session_invalid"
    assert all(row.revoked_at is not None for row in skyhaul.db.stored_sessions(user_id))
    # The session's current token is dead too.
    refreshed = anonymous.auth.refresh(current)
    assert refreshed.status_code == HTTPStatus.UNAUTHORIZED
    assert refreshed.error == "session_invalid"
    reuse = skyhaul.db.audit_entries(action="auth.refresh.reuse", after_id=first_id)
    assert [(e.outcome, str(e.actor_user_id)) for e in reuse] == [("denied", user_id)]


@pytest.mark.parametrize("csrf", ["", "x" * 43], ids=["missing", "wrong"])
def test_a_refresh_with_a_missing_or_wrong_csrf_token_is_403_and_spends_nothing(
    skyhaul: Skyhaul, csrf: str
) -> None:
    anonymous = skyhaul.anonymous_api
    login = _sign_in_new_user(skyhaul)
    session = kept_session(login)

    response = anonymous.auth.refresh(_with_csrf(session, csrf))

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.error == "csrf_failed"
    (stored,) = skyhaul.db.stored_sessions(login.data.user.id)
    assert stored.used_at is None
    assert anonymous.auth.refresh(session).status_code == HTTPStatus.OK


def test_an_access_token_stops_working_when_the_apps_clock_passes_its_expiry(
    skyhaul_with_clock: SkyhaulWithClock,
) -> None:
    skyhaul = skyhaul_with_clock
    refreshed = _refresh(skyhaul, kept_session(_sign_in_new_user(skyhaul)))
    token = StaticToken(Secret(refreshed.data.access_token.get_secret_value()))
    users = skyhaul.sessions.acting_with(token).users

    skyhaul.clock.advance(TOKEN_TTL_S - 1)
    assert users.me().status_code == HTTPStatus.OK
    skyhaul.clock.advance(1)

    response = users.me()
    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.error == "unauthorized"


@pytest.mark.parametrize("refresh_token", ["", "never-issued"], ids=["missing", "unknown"])
def test_a_missing_or_unknown_cookie_is_401_and_clears_both_cookies(
    skyhaul: Skyhaul, refresh_token: str
) -> None:
    anonymous = skyhaul.anonymous_api
    session = kept_session(_sign_in_new_user(skyhaul))

    response = anonymous.auth.refresh(KeptSession(Secret(refresh_token), session.csrf_token))

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.error == "session_invalid"
    assert response.cleared_cookies == {REFRESH_COOKIE, CSRF_COOKIE}


def test_a_refresh_with_no_cookie_at_all_is_401_and_writes_no_audit_row(skyhaul: Skyhaul) -> None:
    skyhaul.log.clear()
    response = skyhaul.anonymous_api.auth.refresh(NO_SESSION)
    (request_id,) = skyhaul.log.correlation_ids

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.error == "session_invalid"
    assert response.cleared_cookies == {REFRESH_COOKIE, CSRF_COOKIE}
    assert skyhaul.db.audit_entries(request_id=request_id) == []


def _unknown_cookie(skyhaul: Skyhaul, login: ApiResponse[SessionResult]) -> KeptSession:
    return KeptSession(Secret("never-issued"), kept_session(login).csrf_token)


def _expired_cookie(skyhaul: Skyhaul, login: ApiResponse[SessionResult]) -> KeptSession:
    _set_to_a_second_ago(skyhaul, login.data.user.id, "expires_at")
    return kept_session(login)


def _revoked_cookie(skyhaul: Skyhaul, login: ApiResponse[SessionResult]) -> KeptSession:
    _set_to_a_second_ago(skyhaul, login.data.user.id, "revoked_at")
    return kept_session(login)


def _wrong_csrf(skyhaul: Skyhaul, login: ApiResponse[SessionResult]) -> KeptSession:
    return _with_csrf(kept_session(login), "z" * 43)


@pytest.mark.parametrize(
    ("present", "error", "reason"),
    [
        (_unknown_cookie, "session_invalid", "unknown"),
        (_expired_cookie, "session_invalid", "expired"),
        (_revoked_cookie, "session_invalid", "revoked"),
        (_wrong_csrf, "csrf_failed", "csrf"),
    ],
    ids=["unknown", "expired", "revoked", "csrf"],
)
def test_a_refused_refresh_with_a_cookie_is_still_audited_with_its_reason(
    skyhaul: Skyhaul,
    present: Callable[[Skyhaul, ApiResponse[SessionResult]], KeptSession],
    error: str,
    reason: str,
) -> None:
    session = present(skyhaul, _sign_in_new_user(skyhaul))
    skyhaul.log.clear()

    response = skyhaul.anonymous_api.auth.refresh(session)

    (request_id,) = skyhaul.log.correlation_ids
    assert response.error == error
    (entry,) = skyhaul.db.audit_entries(request_id=request_id)
    assert (entry.action, entry.outcome) == ("auth.refresh", "failure")
    assert entry.data["reason"] == reason


@pytest.mark.parametrize("column", ["expires_at", "revoked_at"])
def test_an_expired_or_revoked_session_is_401_and_clears_both_cookies(
    skyhaul: Skyhaul, column: str
) -> None:
    anonymous = skyhaul.anonymous_api
    login = _sign_in_new_user(skyhaul)
    _set_to_a_second_ago(skyhaul, login.data.user.id, column)

    response = anonymous.auth.refresh(kept_session(login))

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.error == "session_invalid"
    assert response.cleared_cookies == {REFRESH_COOKIE, CSRF_COOKIE}


def test_a_refresh_of_an_inactive_user_is_401_and_revokes_the_session(skyhaul: Skyhaul) -> None:
    anonymous = skyhaul.anonymous_api
    login = _sign_in_new_user(skyhaul)
    user_id = login.data.user.id
    skyhaul.db.update_user(user_id, is_active=False)

    response = anonymous.auth.refresh(kept_session(login))

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.error == "session_invalid"
    assert response.cleared_cookies == {REFRESH_COOKIE, CSRF_COOKIE}
    assert all(row.revoked_at is not None for row in skyhaul.db.stored_sessions(user_id))


def test_a_sign_out_ends_the_session_and_clears_both_cookies(skyhaul: Skyhaul) -> None:
    anonymous = skyhaul.anonymous_api
    login = _sign_in_new_user(skyhaul)
    session = kept_session(login)

    response = anonymous.auth.logout(session)

    assert response.status_code == HTTPStatus.NO_CONTENT
    assert response.cleared_cookies == {REFRESH_COOKIE, CSRF_COOKIE}
    (stored,) = skyhaul.db.stored_sessions(login.data.user.id)
    assert stored.revoked_at is not None
    refreshed = anonymous.auth.refresh(session)
    assert refreshed.status_code == HTTPStatus.UNAUTHORIZED
    assert refreshed.error == "session_invalid"


def test_a_sign_out_can_be_repeated_also_without_the_refresh_cookie(skyhaul: Skyhaul) -> None:
    anonymous = skyhaul.anonymous_api
    session = kept_session(_sign_in_new_user(skyhaul))
    assert anonymous.auth.logout(session).status_code == HTTPStatus.NO_CONTENT

    repeated = anonymous.auth.logout(session)
    without_cookie = anonymous.auth.logout(KeptSession(Secret(""), session.csrf_token))

    assert repeated.status_code == HTTPStatus.NO_CONTENT
    assert repeated.cleared_cookies == {REFRESH_COOKIE, CSRF_COOKIE}
    assert without_cookie.status_code == HTTPStatus.NO_CONTENT
    assert without_cookie.cleared_cookies == {REFRESH_COOKIE, CSRF_COOKIE}


def test_a_sign_out_with_a_wrong_csrf_token_is_403_and_the_session_lives_on(
    skyhaul: Skyhaul,
) -> None:
    anonymous = skyhaul.anonymous_api
    login = _sign_in_new_user(skyhaul)

    response = anonymous.auth.logout(_with_csrf(kept_session(login), "y" * 43))

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.error == "csrf_failed"
    (stored,) = skyhaul.db.stored_sessions(login.data.user.id)
    assert stored.revoked_at is None


def test_refresh_and_sign_out_each_answer_429_after_30_calls_a_minute_from_one_address(
    skyhaul: Skyhaul,
) -> None:
    anonymous = skyhaul.anonymous_api
    for _ in range(SESSION_LIMIT):
        refused = anonymous.auth.refresh(NO_SESSION)
        assert refused.status_code == HTTPStatus.UNAUTHORIZED
        assert refused.error == "session_invalid"
    refresh = anonymous.auth.refresh(NO_SESSION)
    for _ in range(SESSION_LIMIT):
        signed_out = anonymous.auth.logout(NO_SESSION)
        assert signed_out.status_code == HTTPStatus.NO_CONTENT
        assert signed_out.cleared_cookies == {REFRESH_COOKIE, CSRF_COOKIE}
    logout = anonymous.auth.logout(NO_SESSION)

    assert refresh.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert refresh.error == "rate_limited"
    assert int(refresh.headers["retry-after"]) > 0
    assert logout.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert logout.error == "rate_limited"
    assert int(logout.headers["retry-after"]) > 0


def test_no_audit_entry_or_log_line_holds_a_token_a_csrf_token_or_a_cookie_header(
    skyhaul: Skyhaul, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    anonymous = skyhaul.anonymous_api
    first_id = skyhaul.db.last_audit_id()
    first = kept_session(_sign_in_new_user(skyhaul))
    wrong_csrf = anonymous.auth.refresh(_with_csrf(first, "z" * 43))
    assert wrong_csrf.status_code == HTTPStatus.FORBIDDEN
    assert wrong_csrf.error == "csrf_failed"
    second = kept_session(_refresh(skyhaul, first))
    assert anonymous.auth.logout(second).status_code == HTTPStatus.NO_CONTENT
    signed_out = anonymous.auth.refresh(second)
    assert signed_out.status_code == HTTPStatus.UNAUTHORIZED
    assert signed_out.error == "session_invalid"

    entries = skyhaul.db.audit_entries(after_id=first_id)
    assert {e.action for e in entries} >= {"auth.login", "auth.refresh", "auth.logout"}
    assert any(r.name == "skyhaul_api.access" for r in caplog.records)  # the server logged
    audited = repr([(e.action, e.target_id, e.data) for e in entries])
    # The server's records only: the test's own HTTP client logs the Set-Cookie it receives.
    served = [r for r in caplog.records if not r.name.startswith(CLIENT_LOGGERS)]
    logged = "".join(r.getMessage() + repr(r.__dict__) for r in served)
    text = audited + logged
    for session in (first, second):
        refresh_token_logged = session.refresh_token.reveal() in text
        csrf_token_logged = session.csrf_token.reveal() in text
        assert not refresh_token_logged
        assert not csrf_token_logged
    assert "z" * 43 not in text
    assert REFRESH_COOKIE not in text
    assert "Cookie" not in text


def test_two_refreshes_of_one_cookie_at_once_give_one_new_session_and_one_409(
    skyhaul: Skyhaul,
) -> None:
    anonymous = skyhaul.anonymous_api
    session = kept_session(_sign_in_new_user(skyhaul))
    barrier = threading.Barrier(2)

    def refresh(_: int) -> tuple[int, str]:
        barrier.wait()
        response = anonymous.auth.refresh(session)
        return response.status_code, response.error

    with ThreadPoolExecutor(max_workers=2) as pool:
        answers = sorted(pool.map(refresh, range(2), timeout=10))

    assert answers == [(HTTPStatus.OK, ""), (HTTPStatus.CONFLICT, "refresh_superseded")]
