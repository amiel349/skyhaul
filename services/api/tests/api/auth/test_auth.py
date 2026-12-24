"""Sign-in, tokens, users and the audit log over HTTP (#25): what the login answers and refuses,
its rate limits, a token that stops counting once its user is demoted or disabled, the user
admin rules and their audit. Moved from the integration folder in phase 4 of
docs/architecture/test-architecture.md. Which role may call what is the permission matrix
(test_permissions.py); the token's own rules (expiry, issuer, audience, algorithm, key) are
unit tests (test_auth_units.py). The session cookies are the next auth PR; the first-admin
bootstrap is a CLI and stays in integration."""

from __future__ import annotations

import logging
import secrets
import uuid
from collections.abc import Iterator
from http import HTTPStatus
from typing import TYPE_CHECKING

import jwt
import pytest
from skyhaul_fleet_core.models import AuditEntry, Role, User
from sqlalchemy import func, select

from tests.client.actor import Actor
from tests.client.client import SkyhaulApi
from tests.client.models import GeoPoint, StaffRole
from tests.client.redaction import PLACEHOLDER, Secret
from tests.client.transport import StaticToken

if TYPE_CHECKING:  # the fixture's type; pytest finds the fixture by name
    from ..conftest import Skyhaul

pytestmark = pytest.mark.integration

# From the contract and ADR 0015: tokens last 15 minutes and carry these claims.
TOKEN_TTL_S = 900
CLAIMS = {"iss", "aud", "sub", "role", "iat", "exp", "jti"}
# The login limits (ADR 0011, Config's defaults): 5 a minute per address and email, 20
# per address.
PER_EMAIL = 5
PER_ADDRESS = 20


def _new_email() -> str:
    return f"new-{uuid.uuid4().hex[:8]}@example.com"


def _last_audit_id(skyhaul: Skyhaul) -> int:
    with skyhaul.database() as db:
        return db.scalar(select(func.coalesce(func.max(AuditEntry.id), 0))) or 0


def _audit_since(skyhaul: Skyhaul, first_id: int, action: str) -> list[AuditEntry]:
    with skyhaul.database() as db:
        statement = (
            select(AuditEntry)
            .where(AuditEntry.id > first_id, AuditEntry.action == action)
            .order_by(AuditEntry.id)
        )
        return list(db.scalars(statement))


def test_login_returns_a_15_minute_token_for_the_user_and_me_returns_the_caller(
    skyhaul: Skyhaul, anonymous: SkyhaulApi
) -> None:
    credentials = skyhaul.credentials(skyhaul.add_user(Role.DISPATCHER))

    response = anonymous.auth.login(credentials.email, credentials.password)

    assert response.status_code == HTTPStatus.OK
    result = response.data
    token = skyhaul.redactor.secret(result.access_token.get_secret_value())
    # Read, not verified: the signature and the claims' rules are the unit tests'.
    claims = jwt.decode(token.reveal(), options={"verify_signature": False})
    assert set(claims) == CLAIMS
    assert (claims["sub"], claims["role"]) == (result.user.id, "dispatcher")
    assert claims["exp"] - claims["iat"] == result.expires_in == TOKEN_TTL_S
    me = skyhaul.sessions.acting_with(StaticToken(token)).users.me().data
    assert me == result.user
    with skyhaul.database() as db:
        stored = db.scalar(select(User.password_hash).where(User.id == uuid.UUID(me.id)))
    assert stored is not None
    assert stored.startswith("$argon2id$")
    password_stored = credentials.password.reveal() in stored
    assert not password_stored  # compared first, so that a failure does not print it


def test_a_wrong_password_and_an_unknown_email_get_the_same_401(
    skyhaul: Skyhaul, anonymous: SkyhaulApi
) -> None:
    """So nobody learns which emails exist. The same work on both: test_login_units.py."""
    email = skyhaul.add_user(Role.VIEWER)

    wrong_password = anonymous.auth.login(email, skyhaul.redactor.secret("not-the-password"))
    unknown_email = anonymous.auth.login(_new_email(), skyhaul.redactor.secret("whatever-x"))

    assert wrong_password.status_code == HTTPStatus.UNAUTHORIZED
    assert unknown_email.status_code == HTTPStatus.UNAUTHORIZED
    assert wrong_password.error == unknown_email.error == "invalid_credentials"
    assert wrong_password.detail == unknown_email.detail


@pytest.mark.parametrize("password", ["", "x" * 1025], ids=["empty", "too long"])
def test_an_empty_or_too_long_password_is_422(
    skyhaul: Skyhaul, anonymous: SkyhaulApi, password: str
) -> None:
    email = skyhaul.add_user(Role.VIEWER)

    response = anonymous.auth.login(email, Secret(password))

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.error == "validation_failed"
    assert response.fields == ("password",)


def test_login_answers_429_with_retry_after_after_5_tries_of_one_email_and_audits_each_try(
    skyhaul: Skyhaul, anonymous: SkyhaulApi
) -> None:
    credentials = skyhaul.credentials(skyhaul.add_user(Role.VIEWER))
    wrong = skyhaul.redactor.secret(secrets.token_urlsafe(12))
    first_id = _last_audit_id(skyhaul)

    for _ in range(PER_EMAIL):
        refused = anonymous.auth.login(credentials.email, wrong)
        assert refused.status_code == HTTPStatus.UNAUTHORIZED
        assert refused.error == "invalid_credentials"
    limited = anonymous.auth.login(credentials.email, credentials.password)

    assert limited.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert limited.error == "rate_limited"
    assert int(limited.headers["retry-after"]) > 0
    entries = _audit_since(skyhaul, first_id, "auth.login")
    assert [entry.outcome for entry in entries] == ["failure"] * PER_EMAIL + ["denied"]
    text = repr([(entry.data, entry.target_id) for entry in entries])
    password_logged = credentials.password.reveal() in text
    wrong_password_logged = wrong.reveal() in text
    assert not password_logged
    assert not wrong_password_logged
    assert all(entry.data.get("request_id") for entry in entries)


def test_login_answers_429_after_20_tries_from_one_address_across_emails(
    skyhaul: Skyhaul, anonymous: SkyhaulApi
) -> None:
    wrong = skyhaul.redactor.secret(secrets.token_urlsafe(12))
    first_id = _last_audit_id(skyhaul)

    for _ in range(PER_ADDRESS):
        refused = anonymous.auth.login(_new_email(), wrong)
        assert refused.status_code == HTTPStatus.UNAUTHORIZED
        assert refused.error == "invalid_credentials"
    limited = anonymous.auth.login(_new_email(), wrong)

    assert limited.status_code == HTTPStatus.TOO_MANY_REQUESTS
    assert limited.error == "rate_limited"
    assert int(limited.headers["retry-after"]) > 0
    entries = _audit_since(skyhaul, first_id, "auth.login")
    assert [entry.outcome for entry in entries] == ["failure"] * PER_ADDRESS + ["denied"]
    wrong_password_logged = wrong.reveal() in repr([entry.data for entry in entries])
    assert not wrong_password_logged


def test_a_tampered_token_is_401(skyhaul: Skyhaul) -> None:
    token = skyhaul.actor(Role.ADMIN).token.bearer().reveal()
    tampered = token[:-2] + ("BB" if token.endswith("AA") else "AA")
    stranger = skyhaul.sessions.acting_with(StaticToken(skyhaul.redactor.secret(tampered)))

    response = stranger.users.list()

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.error == "unauthorized"


def test_a_demotion_applies_to_the_next_request(skyhaul: Skyhaul) -> None:
    admin = skyhaul.actor(Role.ADMIN)
    assert admin.api.users.list().status_code == HTTPStatus.OK

    with skyhaul.database() as db:
        db.get_one(User, uuid.UUID(admin.user.id)).role = Role.VIEWER
        db.commit()

    response = admin.api.users.list()
    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.error == "forbidden"
    assert admin.api.drones.list().status_code == HTTPStatus.OK  # what a viewer may still read


def test_a_deactivation_applies_to_the_next_request(skyhaul: Skyhaul) -> None:
    viewer = skyhaul.actor(Role.VIEWER)
    assert viewer.api.drones.list().status_code == HTTPStatus.OK

    with skyhaul.database() as db:
        db.get_one(User, uuid.UUID(viewer.user.id)).is_active = False
        db.commit()

    response = viewer.api.drones.list()
    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.error == "unauthorized"


def test_updating_an_unknown_user_is_404(admin: SkyhaulApi) -> None:
    response = admin.users.update(str(uuid.uuid4()), role=StaffRole.VIEWER)

    assert response.status_code == HTTPStatus.NOT_FOUND
    assert response.error == "not_found"


# ADR 0019: visitor users come only from POST /auth/visitor; /users takes a StaffRole.


def test_a_user_cannot_be_created_as_a_visitor(skyhaul: Skyhaul, admin: SkyhaulApi) -> None:
    password = skyhaul.redactor.secret(secrets.token_urlsafe(16))

    response = admin.users.create(
        _new_email(), password, StaffRole.VIEWER, body={"role": "visitor"}
    )

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.error == "validation_failed"
    assert "role" in response.fields


def test_a_user_cannot_be_changed_into_a_visitor(skyhaul: Skyhaul, admin: SkyhaulApi) -> None:
    viewer = skyhaul.actor(Role.VIEWER)

    response = admin.users.update(viewer.user.id, body={"role": "visitor"})

    assert response.status_code == HTTPStatus.UNPROCESSABLE_ENTITY
    assert response.error == "validation_failed"
    assert "role" in response.fields
    assert viewer.api.users.me().data.role == "viewer"


def test_an_email_can_be_used_only_once(skyhaul: Skyhaul, admin: SkyhaulApi) -> None:
    email = _new_email()
    password = skyhaul.redactor.secret(secrets.token_urlsafe(16))
    assert admin.users.create(email, password, StaffRole.VIEWER).status_code == HTTPStatus.CREATED

    response = admin.users.create(email, password, StaffRole.VIEWER)

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.error == "email_taken"


def test_creating_and_updating_a_user_is_audited_with_the_request(skyhaul: Skyhaul) -> None:
    admin = skyhaul.actor(Role.ADMIN)
    password = skyhaul.redactor.secret(secrets.token_urlsafe(16))

    skyhaul.log.clear()
    created = admin.api.users.create(_new_email(), password, StaffRole.VIEWER)
    (create_request,) = skyhaul.log.correlation_ids
    user_id = created.data.id
    skyhaul.log.clear()
    updated = admin.api.users.update(user_id, role=StaffRole.DISPATCHER, is_active=False)
    (update_request,) = skyhaul.log.correlation_ids

    assert created.status_code == HTTPStatus.CREATED
    assert updated.status_code == HTTPStatus.OK
    assert (updated.data.role, updated.data.is_active) == ("dispatcher", False)
    with skyhaul.database() as db:
        statement = select(AuditEntry).where(AuditEntry.target_id == user_id)
        entries = {entry.action: entry for entry in db.scalars(statement)}
    assert {str(entry.actor_user_id) for entry in entries.values()} == {admin.user.id}
    assert entries["user.create"].data["request_id"] == create_request
    assert entries["user.update"].data["request_id"] == update_request
    password_logged = password.reveal() in repr(entries["user.create"].data)
    assert not password_logged


def test_the_audit_log_is_listed_newest_first(skyhaul: Skyhaul, admin: SkyhaulApi) -> None:
    password = skyhaul.redactor.secret(secrets.token_urlsafe(16))
    user = admin.users.create(_new_email(), password, StaffRole.VIEWER).data
    assert admin.users.deactivate(user.id).status_code == HTTPStatus.OK

    response = admin.audit.list(limit=2)

    assert response.status_code == HTTPStatus.OK
    assert [(entry.action, entry.target_id) for entry in response.data.items] == [
        ("user.update", user.id),
        ("user.create", user.id),
    ]


def test_no_token_or_password_reaches_the_logs_or_an_error_body(
    skyhaul: Skyhaul, anonymous: SkyhaulApi, caplog: pytest.LogCaptureFixture
) -> None:
    viewer = skyhaul.actor(Role.VIEWER)
    token = viewer.token.bearer().reveal()
    wrong = skyhaul.redactor.secret(secrets.token_urlsafe(16))
    caplog.set_level(logging.DEBUG)
    bad_token = StaticToken(skyhaul.redactor.secret(token + "x"))

    login = anonymous.auth.login(viewer.credentials.email, wrong)
    assert login.status_code == HTTPStatus.UNAUTHORIZED
    audit = viewer.api.audit.list()
    assert audit.status_code == HTTPStatus.FORBIDDEN
    tampered = skyhaul.sessions.acting_with(bad_token).users.list()
    assert tampered.status_code == HTTPStatus.UNAUTHORIZED
    register = viewer.api.drones.register("ab-d001", "Test drone", GeoPoint(lat=0, lon=0))
    assert register.status_code == HTTPStatus.FORBIDDEN
    assert viewer.api.drones.list().status_code == HTTPStatus.OK

    # An ApiResponse prints its error, detail, fields and headers.
    bodies = [str(login), str(audit), str(tampered), str(register)]
    assert not [body for body in bodies if PLACEHOLDER in body]
    logged = caplog.text + "".join(r.getMessage() + repr(r.__dict__) for r in caplog.records)
    for text in (logged, *bodies):
        token_leaked = token in text
        password_leaked = viewer.credentials.password.reveal() in text
        wrong_password_leaked = wrong.reveal() in text
        assert not token_leaked
        assert not password_leaked
        assert not wrong_password_leaked
        assert "Bearer " not in text
        assert "Authorization" not in text


@pytest.fixture
def only_active_admin(skyhaul: Skyhaul) -> Iterator[Actor]:
    """A new admin, with every other admin deactivated until the test is over, also a failed
    one."""
    admin = skyhaul.actor(Role.ADMIN)
    with skyhaul.database() as db:
        others = list(
            db.scalars(
                select(User).where(
                    User.role == Role.ADMIN, User.id != uuid.UUID(admin.user.id), User.is_active
                )
            )
        )
        for other in others:
            other.is_active = False
        db.commit()
    yield admin
    with skyhaul.database() as db:
        for other in others:
            db.get_one(User, other.id).is_active = True
        db.commit()


def test_the_last_active_admin_cannot_be_demoted_or_deactivated(
    skyhaul: Skyhaul, only_active_admin: Actor
) -> None:
    admin = only_active_admin

    demoted = admin.api.users.update(admin.user.id, role=StaffRole.DISPATCHER)
    deactivated = admin.api.users.deactivate(admin.user.id)

    assert demoted.status_code == HTTPStatus.CONFLICT
    assert demoted.error == "last_admin"
    assert deactivated.status_code == HTTPStatus.CONFLICT
    assert deactivated.error == "last_admin"

    skyhaul.add_user(Role.ADMIN)  # no longer the last one
    response = admin.api.users.update(admin.user.id, role=StaffRole.VIEWER)
    assert response.status_code == HTTPStatus.OK
    assert response.data.role == "viewer"
