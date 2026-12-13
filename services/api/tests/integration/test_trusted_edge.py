"""Behind the public demo's trusted edge (ADR 0027), the audit log and the per-address limits
see the visitor's address that nginx forwards, and only with nginx's secret."""

from __future__ import annotations

import secrets
from dataclasses import replace

import pytest
from flask import Flask
from skyhaul_api.client_ip import CLIENT_IP_HEADER, EDGE_HEADER
from skyhaul_api.openapi import API_PREFIX
from skyhaul_fleet_core.models import AuditEntry, Role, User
from sqlalchemy import select
from sqlalchemy.orm import Session

from .test_auth_and_registry import MakeUser

pytestmark = pytest.mark.integration

TOKEN = secrets.token_urlsafe(32)
VISITOR_IP = "203.0.113.7"


@pytest.fixture
def edge_app(api_app: Flask, monkeypatch: pytest.MonkeyPatch) -> Flask:
    config = replace(api_app.extensions["skyhaul.config"], trusted_edge=True, edge_token=TOKEN)
    monkeypatch.setitem(api_app.extensions, "skyhaul.config", config)
    return api_app


def _failed_login_ip(app: Flask, user: User, headers: dict[str, str], db: Session) -> str | None:
    response = app.test_client().post(
        f"{API_PREFIX}/auth/login",
        json={"email": user.email, "password": "not-the-password"},
        headers=headers,
    )
    assert response.status_code == 401
    db.expire_all()
    entries = db.scalars(
        select(AuditEntry)
        .filter_by(action="auth.login", outcome="failure", target_id=str(user.id))
        .order_by(AuditEntry.id)
    )
    ip = list(entries)[-1].ip
    return None if ip is None else str(ip)  # INET reads back as an address object


def test_the_audit_log_keeps_the_address_nginx_vouches_for(
    edge_app: Flask, make_user: MakeUser, db_session: Session
) -> None:
    user = make_user(Role.VIEWER)

    ip = _failed_login_ip(
        edge_app, user, {CLIENT_IP_HEADER: VISITOR_IP, EDGE_HEADER: TOKEN}, db_session
    )

    assert ip == VISITOR_IP


def test_an_address_sent_without_nginxs_secret_is_not_believed(
    edge_app: Flask, make_user: MakeUser, db_session: Session
) -> None:
    """What a container on the internal network, or any request that skipped nginx, sends."""
    user = make_user(Role.VIEWER)

    ip = _failed_login_ip(
        edge_app, user, {CLIENT_IP_HEADER: VISITOR_IP, EDGE_HEADER: "forged"}, db_session
    )

    assert ip is None
