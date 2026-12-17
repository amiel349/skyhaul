"""Session refresh against real Postgres and Redis (#75, ADR 0018). One test per acceptance
criterion. The clients keep no cookie jar: each request sends its cookie explicitly."""

from __future__ import annotations

import re
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from api_support.skyhaul_client import SkyhaulClient
from flask import Flask
from skyhaul_api.auth.tokens import TOKEN_TTL
from skyhaul_fleet_core.clock import FakeClock
from skyhaul_fleet_core.models import AuditEntry, RefreshToken, Role, User
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from werkzeug.test import TestResponse

from .conftest import Stack

pytestmark = pytest.mark.integration


MakeUser = Callable[[Role], User]


class Login:
    """The refresh cookie and CSRF token of a login or refresh response."""

    def __init__(self, response: TestResponse) -> None:
        assert response.status_code == 200, response.get_json()
        self.token = cookie(response, "skyhaul_refresh")
        self.csrf: str = response.get_json()["csrf_token"]


SignIn = Callable[[User], Login]


def set_cookie_header(response: TestResponse, name: str) -> str:
    return next(h for h in response.headers.getlist("Set-Cookie") if h.startswith(f"{name}="))


def cookie(response: TestResponse, name: str) -> str:
    found = re.match(rf"{name}=([^;]*)", set_cookie_header(response, name))
    assert found
    return found.group(1)


@pytest.fixture
def client(api_app: Flask) -> SkyhaulClient:
    return SkyhaulClient(api_app, use_cookies=False)


@pytest.fixture
def login(client: SkyhaulClient, password: str) -> SignIn:
    def sign_in(user: User) -> Login:
        return Login(client.auth.login(user.email, password))

    return sign_in


def rows_of(session: Session, user: User) -> list[RefreshToken]:
    session.expire_all()
    return list(session.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id)))


def last_audit_id(session: Session) -> int:
    return int(session.scalar(select(func.coalesce(func.max(AuditEntry.id), 0))) or 0)


def audit_since(session: Session, first_id: int) -> list[AuditEntry]:
    session.expire_all()
    return list(session.scalars(select(AuditEntry).where(AuditEntry.id > first_id)))


def assert_cleared(response: TestResponse) -> None:
    for name in ("skyhaul_refresh", "skyhaul_csrf"):
        header = set_cookie_header(response, name)
        assert header.startswith(f"{name}=;")
        assert "Max-Age=0" in header


def test_login_sets_the_refresh_and_csrf_cookies_and_returns_csrf_token(
    client: SkyhaulClient, password: str, make_user: MakeUser
) -> None:
    user = make_user(Role.VIEWER)
    response = client.auth.login(user.email, password)
    body = response.get_json()
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", body["csrf_token"])
    refresh = set_cookie_header(response, "skyhaul_refresh").split("; ")
    csrf = set_cookie_header(response, "skyhaul_csrf").split("; ")
    for flag in ("HttpOnly", "SameSite=Strict", "Path=/api/v1/auth", "Secure", "Max-Age=604800"):
        assert flag in refresh
    for flag in ("SameSite=Strict", "Path=/", "Secure", "Max-Age=604800"):
        assert flag in csrf
    assert "HttpOnly" not in csrf
    assert cookie(response, "skyhaul_csrf") == body["csrf_token"]
    assert cookie(response, "skyhaul_refresh") not in response.get_data(as_text=True)


def test_refresh_returns_a_new_access_token_and_rotates_the_cookie(
    client: SkyhaulClient, login: SignIn, make_user: MakeUser
) -> None:
    user = make_user(Role.DISPATCHER)
    first = login(user)
    response = client.auth.refresh(first.token, first.csrf)
    body = response.get_json()
    assert response.status_code == 200
    assert set(body) == {"access_token", "token_type", "expires_in", "user", "csrf_token"}
    assert body["user"]["id"] == str(user.id)
    assert cookie(response, "skyhaul_refresh") != first.token
    assert body["csrf_token"] != first.csrf
    me = client.with_token(body["access_token"]).auth.me()
    assert me.status_code == 200
    # The old token is refused: within the grace window with 409, issuing nothing.
    again = client.auth.refresh(first.token, first.csrf)
    assert again.status_code == 409
    assert again.get_json()["error"] == "refresh_superseded"
    assert "Set-Cookie" not in again.headers


@dataclass
class Clocked:
    """An app whose clock only the test moves, and a client without a cookie jar for it."""

    client: SkyhaulClient
    clock: FakeClock

    def sign_in(self, user: User, password: str) -> Login:
        return Login(self.client.auth.login(user.email, password))


@pytest.fixture
def clocked(stack: Stack, make_app: Callable[..., Flask]) -> Clocked:
    clock = FakeClock(wall_start=datetime.now(UTC))
    return Clocked(SkyhaulClient(make_app(stack.config(), clock), use_cookies=False), clock)


def test_reuse_after_the_grace_window_revokes_the_family(
    clocked: Clocked, make_user: MakeUser, password: str, db_session: Session
) -> None:
    client = clocked.client
    user = make_user(Role.VIEWER)
    first = clocked.sign_in(user, password)
    current = Login(client.auth.refresh(first.token, first.csrf))
    clocked.clock.advance(11)  # the grace window is 10 s
    mark = last_audit_id(db_session)

    replay = client.auth.refresh(first.token, first.csrf)
    assert replay.status_code == 401
    assert replay.get_json()["error"] == "session_invalid"
    assert all(row.revoked_at is not None for row in rows_of(db_session, user))
    assert client.auth.refresh(current.token, current.csrf).status_code == 401
    reuse = [e for e in audit_since(db_session, mark) if e.action == "auth.refresh.reuse"]
    assert [(e.outcome, e.actor_user_id) for e in reuse] == [("denied", user.id)]


def test_missing_or_wrong_csrf_is_403_and_rotates_nothing(
    client: SkyhaulClient, login: SignIn, make_user: MakeUser, db_session: Session
) -> None:
    user = make_user(Role.VIEWER)
    session = login(user)
    for csrf in (None, "x" * 43):
        response = client.auth.refresh(session.token, csrf)
        assert response.status_code == 403
        assert response.get_json()["error"] == "csrf_failed"
    rows = rows_of(db_session, user)
    assert len(rows) == 1
    assert rows[0].used_at is None
    assert client.auth.refresh(session.token, session.csrf).status_code == 200


def test_an_access_token_stops_working_when_the_apps_clock_passes_its_expiry(
    clocked: Clocked, make_user: MakeUser, password: str
) -> None:
    session = clocked.sign_in(make_user(Role.VIEWER), password)
    token = clocked.client.auth.refresh(session.token, session.csrf).get_json()["access_token"]
    me = clocked.client.with_token(token)

    clocked.clock.advance(TOKEN_TTL.total_seconds() - 1)
    assert me.auth.me().status_code == 200
    clocked.clock.advance(1)
    assert me.auth.me().status_code == 401


@pytest.mark.parametrize("case", ["unknown", "expired", "revoked", "inactive", "no-cookie"])
def test_a_dead_cookie_or_an_inactive_user_is_401_and_clears_the_cookies(
    case: str, client: SkyhaulClient, login: SignIn, make_user: MakeUser, db_session: Session
) -> None:
    user = make_user(Role.VIEWER)
    session = login(user)
    token: str | None = {"unknown": uuid.uuid4().hex, "no-cookie": None}.get(case, session.token)
    changes: dict[str, dict[str, Any]] = {
        "expired": {"expires_at": datetime.now(UTC) - timedelta(seconds=1)},
        "revoked": {"revoked_at": datetime.now(UTC)},
    }
    if case in changes:
        db_session.execute(
            update(RefreshToken).where(RefreshToken.user_id == user.id).values(**changes[case])
        )
    if case == "inactive":
        db_session.execute(update(User).where(User.id == user.id).values(is_active=False))
    db_session.commit()

    response = client.auth.refresh(token, session.csrf)
    assert response.status_code == 401
    assert response.get_json()["error"] == "session_invalid"
    assert_cleared(response)
    if case == "inactive":
        assert all(row.revoked_at is not None for row in rows_of(db_session, user))


def test_logout_revokes_the_family_and_is_idempotent(
    client: SkyhaulClient, login: SignIn, make_user: MakeUser, db_session: Session
) -> None:
    user = make_user(Role.VIEWER)
    session = login(user)
    assert client.auth.logout(session.token, "y" * 43).status_code == 403
    assert rows_of(db_session, user)[0].revoked_at is None

    first = client.auth.logout(session.token, session.csrf)
    assert first.status_code == 204
    assert_cleared(first)
    assert rows_of(db_session, user)[0].revoked_at is not None
    assert client.auth.refresh(session.token, session.csrf).status_code == 401
    for token in (session.token, None):
        again = client.auth.logout(token, session.csrf)
        assert again.status_code == 204
        assert_cleared(again)


def test_refresh_and_logout_are_rate_limited_per_ip_without_a_bearer(client: SkyhaulClient) -> None:
    env = {"REMOTE_ADDR": "198.51.100.30"}
    for operation, status in ((client.auth.refresh, 401), (client.auth.logout, 204)):
        statuses = [operation(environ_base=env).status_code for _ in range(31)]
        assert statuses[:30] == [status] * 30
        assert statuses[30] == 429


def test_audit_entries_never_hold_tokens_csrf_or_cookie_headers(
    client: SkyhaulClient, login: SignIn, make_user: MakeUser, db_session: Session
) -> None:
    mark = last_audit_id(db_session)
    first = login(make_user(Role.VIEWER))
    client.auth.refresh(first.token, "z" * 43)
    second = Login(client.auth.refresh(first.token, first.csrf))
    client.auth.logout(second.token, second.csrf)
    client.auth.refresh(second.token, second.csrf)

    entries = audit_since(db_session, mark)
    assert {e.action for e in entries} >= {"auth.login", "auth.refresh", "auth.logout"}
    text = repr([(e.action, e.target_id, e.data) for e in entries])
    for secret in (first.token, first.csrf, second.token, second.csrf, "z" * 43):
        assert secret not in text
    assert "skyhaul_refresh" not in text
    assert "Cookie" not in text


def test_two_concurrent_refreshes_give_one_200_and_one_409(
    api_app: Flask, login: SignIn, make_user: MakeUser
) -> None:
    session = login(make_user(Role.VIEWER))
    barrier = threading.Barrier(2)
    statuses: list[int] = []

    def refresh() -> None:
        client = SkyhaulClient(api_app, use_cookies=False)
        barrier.wait()
        statuses.append(client.auth.refresh(session.token, session.csrf).status_code)

    threads = [threading.Thread(target=refresh) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert sorted(statuses) == [200, 409]
