"""Behind the public demo's trusted edge (ADR 0027), the audit log and the per-address limits
see the visitor's address that nginx forwards, and only with nginx's secret."""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from skyhaul_api.config import Config
from skyhaul_fleet_core.models import AuditEntry, Role, User
from sqlalchemy import select
from stack_support import Stack

from tests.client.redaction import Secret

if TYPE_CHECKING:  # the fixture's type; pytest finds the fixture by name
    from ..conftest import Skyhaul

pytestmark = pytest.mark.integration

TOKEN = secrets.token_urlsafe(32)
VISITOR_IP = "203.0.113.7"


@pytest.fixture
def skyhaul_at_the_edge(
    stack: Stack, skyhaul_on: Callable[[Config], AbstractContextManager[Skyhaul]]
) -> Iterator[Skyhaul]:
    with skyhaul_on(stack.config(trusted_edge=True, edge_token=TOKEN)) as skyhaul:
        yield skyhaul


def failed_login_ip(skyhaul: Skyhaul, forwarded: Mapping[str, str]) -> str | None:
    """The address the audit log keeps for a wrong password sent with the ``forwarded`` headers."""
    email = skyhaul.add_user(Role.VIEWER)
    with skyhaul.sessions_sending(forwarded) as sessions:
        response = sessions.anonymous().auth.login(email, Secret("not-the-password"))
    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.error == "invalid_credentials"
    with skyhaul.database() as db:
        user_id = db.scalars(select(User.id).where(User.email == email)).one()
        ip = db.scalars(
            select(AuditEntry.ip).filter_by(
                action="auth.login", outcome="failure", target_id=str(user_id)
            )
        ).one()
    return None if ip is None else str(ip)  # INET reads back as an address object


def test_the_audit_log_keeps_the_address_nginx_vouches_for(skyhaul_at_the_edge: Skyhaul) -> None:
    ip = failed_login_ip(
        skyhaul_at_the_edge,
        {"X-Skyhaul-Client-IP": VISITOR_IP, "X-Skyhaul-Edge": TOKEN},
    )

    assert ip == VISITOR_IP


def test_an_address_sent_without_nginxs_secret_is_not_believed(
    skyhaul_at_the_edge: Skyhaul,
) -> None:
    """What a container on the internal network, or any request that skipped nginx, sends."""
    ip = failed_login_ip(
        skyhaul_at_the_edge,
        {"X-Skyhaul-Client-IP": VISITOR_IP, "X-Skyhaul-Edge": "forged"},
    )

    assert ip is None
