"""The first-admin bootstrap (#25): a CLI command, run here against real Postgres, and the
check that no public route signs anyone up. The admin it makes is read from the database. Sign-in,
tokens, users and the audit log over HTTP are in services/api/tests/api/auth (phase 4 of
docs/architecture/test-architecture.md), the drone registry in services/api/tests/api/fleet."""

from __future__ import annotations

import secrets
import uuid

import pytest
from flask import Flask
from skyhaul_api.auth.passwords import verify_password
from skyhaul_api.auth.permissions import PUBLIC, access_of
from skyhaul_fleet_core.models import Role, User
from sqlalchemy import func, select
from sqlalchemy.orm import Session

pytestmark = pytest.mark.integration


def test_bootstrap_creates_the_first_admin_once_and_there_is_no_signup(
    api_app: Flask, db_session: Session
) -> None:
    email = f"boot-{uuid.uuid4().hex[:8]}@example.com"
    boot_password = secrets.token_urlsafe(16)
    runner = api_app.test_cli_runner()
    result = runner.invoke(
        args=["skyhaul", "bootstrap", "--admin-email", email], input=boot_password + "\n"
    )
    assert result.exit_code == 0, result.output
    assert boot_password not in result.output
    admin = db_session.scalars(select(User).where(User.email == email)).one()
    assert admin.role is Role.ADMIN
    assert admin.password_hash is not None
    assert verify_password(admin.password_hash, boot_password)

    again = runner.invoke(
        args=["skyhaul", "bootstrap", "--admin-email", email],
        input=secrets.token_urlsafe(16) + "\n",
    )
    assert again.exit_code != 0
    count = db_session.scalar(select(func.count()).select_from(User).where(User.email == email))
    assert count == 1
    signup_like = {
        r.rule
        for r in api_app.url_map.iter_rules()
        if access_of(api_app.view_functions[r.endpoint]) == PUBLIC
    }
    assert not any("signup" in r or "register" in r for r in signup_like)
    assert ("POST", "/api/v1/users") not in {
        (m, r.rule)
        for r in api_app.url_map.iter_rules()
        for m in r.methods or ()
        if access_of(api_app.view_functions[r.endpoint]) == PUBLIC
    }
