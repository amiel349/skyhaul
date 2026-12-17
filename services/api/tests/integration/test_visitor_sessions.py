"""Visitor sessions against real Postgres and Redis (#84, ADR 0019). One test per acceptance
criterion; the off switch, ``refresh_ttl`` and the ``ns`` claim are unit tests
(``test_visitor_units.py``). Sandboxes are switched on per test through the app's config.
The clients keep no cookie jar: each request sends its cookie explicitly."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import redis
from api_support.fake_control import FakeControl
from api_support.skyhaul_client import Actor, SkyhaulClient
from flask import Flask
from skyhaul_api.auth import routes as auth_routes
from skyhaul_fleet_core.models import (
    AuditEntry,
    Command,
    CommandStatus,
    Drone,
    RefreshToken,
    Role,
    User,
)
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from stack_support import Stack
from werkzeug.test import TestResponse

pytestmark = pytest.mark.integration

MakeUser = Callable[[Role], User]
VISITOR_EMAIL = re.compile(r"^visitor-[0-9a-f-]{36}@visitor\.invalid$")


@pytest.fixture
def client(stack: Stack, make_app: Callable[..., Flask]) -> Iterator[SkyhaulClient]:
    """A cookie-less client of an app with SANDBOX_ENABLED=true and a fake simulator."""
    control = FakeControl(stack.redis_url)
    app = make_app(stack.config(sandbox_enabled=True), sandbox_control=control)
    yield SkyhaulClient(app, use_cookies=False)
    control.close()


def cookie(response: TestResponse, name: str) -> str:
    header = next(h for h in response.headers.getlist("Set-Cookie") if h.startswith(f"{name}="))
    return header.split(";")[0].removeprefix(f"{name}=")


def set_cookie_flags(response: TestResponse, name: str) -> list[str]:
    header = next(h for h in response.headers.getlist("Set-Cookie") if h.startswith(f"{name}="))
    return header.split("; ")[1:]


def started(response: TestResponse) -> dict[str, Any]:
    assert response.status_code == 201, response.get_json()
    body: dict[str, Any] = response.get_json()
    return body


def test_a_visitor_session_is_a_passwordless_visitor_user_with_an_adr_0018_session(
    client: SkyhaulClient, make_user: MakeUser, password: str, db_session: Session
) -> None:
    # A planted (or earlier) refresh cookie is revoked first, as on login.
    staff = make_user(Role.VIEWER)
    planted = cookie(client.auth.login(staff.email, password), "skyhaul_refresh")

    response = client.auth.start_visitor(headers={"Cookie": f"skyhaul_refresh={planted}"})
    body = started(response)
    assert set(body) == {"access_token", "token_type", "expires_in", "user", "csrf_token"}
    assert (body["user"]["role"], body["token_type"], body["expires_in"]) == (
        "visitor",
        "Bearer",
        900,
    )
    assert VISITOR_EMAIL.match(body["user"]["email"])
    db_session.expire_all()
    user = db_session.get_one(User, uuid.UUID(body["user"]["id"]))
    assert (user.role, user.password_hash) == (Role.VISITOR, None)

    refresh_flags = set_cookie_flags(response, "skyhaul_refresh")
    for flag in ("HttpOnly", "SameSite=Strict", "Path=/api/v1/auth", "Max-Age=7200"):
        assert flag in refresh_flags
    assert cookie(response, "skyhaul_csrf") == body["csrf_token"]
    family = db_session.scalars(select(RefreshToken).where(RefreshToken.user_id == user.id)).one()
    assert family.expires_at - family.issued_at == timedelta(hours=2)
    staff_rows = db_session.scalars(select(RefreshToken).where(RefreshToken.user_id == staff.id))
    assert all(row.revoked_at is not None for row in staff_rows)

    token = cookie(response, "skyhaul_refresh")
    refreshed = client.auth.refresh(token, body["csrf_token"])
    assert refreshed.status_code == 200
    assert refreshed.get_json()["user"]["id"] == str(user.id)
    assert client.with_token(body["access_token"]).auth.me().get_json()["role"] == "visitor"
    audit = db_session.scalars(
        select(AuditEntry).where(
            AuditEntry.action == "auth.visitor", AuditEntry.actor_user_id == user.id
        )
    ).one()
    assert audit.outcome == "success"
    assert token not in repr(audit.data)


def test_the_body_must_be_the_json_object_and_nothing_else(client: SkyhaulClient) -> None:
    for options, status in (
        ({"data": ""}, 415),  # no body at all
        ({"data": "x=1", "content_type": "application/x-www-form-urlencoded"}, 415),
        ({"data": "{}", "content_type": "text/plain"}, 415),
        ({"json": {"role": "admin"}}, 422),
        ({"json": []}, 422),
        ({"data": "{", "content_type": "application/json"}, 400),
    ):
        response = client.auth.start_visitor(**options)
        assert response.status_code == status, options
        assert "Set-Cookie" not in response.headers


def test_a_visitor_address_never_signs_in_and_fails_like_an_unknown_email(
    client: SkyhaulClient, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    visitor = started(client.auth.start_visitor())["user"]
    dummy_calls: list[str] = []
    real_dummy = auth_routes.verify_dummy
    monkeypatch.setattr(
        auth_routes, "verify_dummy", lambda p: dummy_calls.append(p) or real_dummy(p)
    )

    as_visitor = client.auth.login(visitor["email"], "any-password-1")
    unknown = client.auth.login("nobody-at-all@example.com", "any-password-2")
    assert as_visitor.status_code == unknown.status_code == 401
    strip = lambda body: {k: v for k, v in body.items() if k != "request_id"}  # noqa: E731
    assert strip(as_visitor.get_json()) == strip(unknown.get_json())
    assert dummy_calls == ["any-password-1", "any-password-2"]  # same work, same timing
    assert "Set-Cookie" not in as_visitor.headers


def test_a_visitor_session_has_no_admin_permission(client: SkyhaulClient) -> None:
    token = started(client.auth.start_visitor())["access_token"]
    visitor = client.with_token(token)
    body = {"id": "vis-d001", "name": "x", "home": {"lat": 0, "lon": 0}}
    for response in (
        visitor.drone.register(body),  # drone:admin
        visitor.drone.remove("vis-d001"),  # drone:admin
        visitor.user.list(),  # user:admin
        visitor.audit.list(),  # audit:read
    ):
        assert response.status_code == 403
        assert response.get_json()["error"] == "forbidden"


def _end_minute_window(stack: Stack) -> None:
    """Delete the 5/minute counters, so the next calls count against the daily cap only."""
    client = redis.Redis.from_url(stack.redis_url)
    keys = list(client.scan_iter(match="*/5/1/minute"))
    assert keys, "the minute counter key format changed"
    client.delete(*keys)


def test_visitor_sessions_are_limited_to_5_a_minute_and_30_a_day_per_ip(
    client: SkyhaulClient, stack: Stack
) -> None:
    env = {"REMOTE_ADDR": "198.51.100.40"}
    statuses = [client.auth.start_visitor(environ_base=env).status_code for _ in range(6)]
    assert statuses == [201] * 5 + [429]
    minute = client.auth.start_visitor(environ_base=env)
    assert minute.get_json()["error"] == "rate_limited"
    assert int(minute.headers["Retry-After"]) > 0
    # Another address is not affected.
    other = client.auth.start_visitor(environ_base={"REMOTE_ADDR": "198.51.100.41"})
    assert other.status_code == 201

    for _ in range(5):  # sessions 6 to 30 of the day
        _end_minute_window(stack)
        batch = [client.auth.start_visitor(environ_base=env).status_code for _ in range(5)]
        assert batch == [201] * 5
    _end_minute_window(stack)
    daily = client.auth.start_visitor(environ_base=env)
    assert daily.status_code == 429
    assert daily.get_json()["error"] == "visitor_daily_limit"
    assert int(daily.headers["Retry-After"]) > 60


def test_prune_visitors_deletes_only_visitors_whose_session_is_over(
    api_app: Flask, client: SkyhaulClient, make_user: MakeUser, db_session: Session
) -> None:
    def visitor() -> tuple[uuid.UUID, str, str]:
        body = started(response := client.auth.start_visitor())
        return (
            uuid.UUID(body["user"]["id"]),
            cookie(response, "skyhaul_refresh"),
            body["csrf_token"],
        )

    def expire(user_id: uuid.UUID) -> None:
        db_session.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id)
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )

    live, _, _ = visitor()
    logged_out, token, csrf = visitor()
    assert client.auth.logout(token, csrf).status_code == 204
    expired, _, _ = visitor()
    expire(expired)
    # Dead, but a fleet row still points at it (the sandbox stop of #85 deletes those first).
    referenced, _, _ = visitor()
    expire(referenced)
    drone = f"prune{uuid.uuid4().hex[:8]}-d001"
    db_session.add(Drone(id=drone, name="Prune drone", home_lat=0, home_lon=0))
    db_session.flush()
    db_session.add(
        Command(
            id=uuid.uuid4(),
            drone_id=drone,
            type="LAND",
            payload={},
            correlation_id=uuid.uuid4(),
            status=CommandStatus.SENT,
            requested_by=referenced,
        )
    )
    staff = make_user(Role.VIEWER)  # commits; staff are never candidates

    result = api_app.test_cli_runner().invoke(args=["skyhaul", "prune-visitors"])
    assert result.exit_code == 0, result.output

    db_session.expire_all()
    candidates = [live, logged_out, expired, referenced, staff.id]
    remaining = set(db_session.scalars(select(User.id).where(User.id.in_(candidates))))
    assert remaining == {live, referenced, staff.id}
    tokens = select(func.count()).select_from(RefreshToken)
    assert db_session.scalar(tokens.where(RefreshToken.user_id.in_([logged_out, expired]))) == 0
    # Their audit entries stay; only the link to the deleted user is cleared.
    kept = db_session.scalars(
        select(AuditEntry).where(
            AuditEntry.action == "auth.visitor", AuditEntry.target_id == str(expired)
        )
    ).one()
    assert kept.actor_user_id is None


def test_users_lists_and_changes_staff_only(
    admin: Actor, client: SkyhaulClient, db_session: Session
) -> None:
    visitor_id = started(client.auth.start_visitor())["user"]["id"]
    listed: set[str] = set()
    cursor: str | None = None
    while True:
        query = {"limit": "200"} | ({"cursor": cursor} if cursor else {})
        page = admin.client.user.list(query=query).get_json()
        listed |= {item["id"] for item in page["items"]}
        if not (cursor := page["next_cursor"]):
            break
    assert str(admin.user.id) in listed
    assert visitor_id not in listed

    for change in ({"role": "admin"}, {"is_active": False}):
        response = admin.client.user.update(visitor_id, change)
        assert response.status_code == 404
        assert response.get_json()["error"] == "not_found"
    db_session.expire_all()
    stored = db_session.get_one(User, uuid.UUID(visitor_id))
    assert (stored.role, stored.is_active) == (Role.VISITOR, True)
