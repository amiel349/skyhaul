"""Visitor sessions without a database (#84): the off switch and the ``ns`` claim. The session
itself, the body rule and the limits are API-layer tests (``api/sandboxes/test_visitors.py``);
pruning is an integration test (``integration/test_visitor_prune.py``)."""

from __future__ import annotations

import uuid
from http import HTTPStatus

import pytest
from flask.testing import FlaskClient
from skyhaul_api import tenancy
from skyhaul_api.auth.sessions import access_claims
from skyhaul_api.config import load_config
from skyhaul_api.openapi import API_PREFIX
from skyhaul_fleet_core.models import Role, User


def test_sandboxes_are_off_by_default_and_then_the_visitor_route_is_an_unknown_path(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name, value in {
        "DATABASE_URL": "postgresql+psycopg://u@db/x",
        "REDIS_URL": "redis://redis:6379/0",
        "JWT_SECRET": "j" * 32,
        "RABBITMQ_HOST": "mq",
        "RABBITMQ_USER": "u",
        "RABBITMQ_PASSWORD": "p",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("SANDBOX_ENABLED", raising=False)
    assert load_config().sandbox_enabled is False

    # The app has no reachable Redis or Postgres: the off route touches neither.
    visitor = client.post(f"{API_PREFIX}/auth/visitor", json={})
    unknown = client.post(f"{API_PREFIX}/auth/no-such-route", json={})
    assert visitor.status_code == unknown.status_code == HTTPStatus.NOT_FOUND
    strip = lambda body: {k: v for k, v in body.items() if k != "request_id"}  # noqa: E731
    assert strip(visitor.get_json()) == strip(unknown.get_json())
    assert "Set-Cookie" not in visitor.headers


def test_access_claims_add_the_namespace_for_a_visitor_with_a_sandbox_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tenancy, "visitor_namespace", lambda _user_id: "sbabcdefghij")
    visitor = User(id=uuid.uuid4(), email="v@visitor.invalid", role=Role.VISITOR)
    staff = User(id=uuid.uuid4(), email="s@example.com", role=Role.DISPATCHER)
    assert access_claims(visitor)["ns"] == "sbabcdefghij"
    assert "ns" not in access_claims(staff)

    monkeypatch.setattr(tenancy, "visitor_namespace", lambda _user_id: None)
    assert "ns" not in access_claims(visitor)
