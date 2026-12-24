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
from typing import TYPE_CHECKING

import jwt
import pytest
from skyhaul_fleet_core.models import AuditEntry, Role, User
from sqlalchemy import func, select

from tests.client.actor import Actor
from tests.client.models import GeoPoint, StaffRole
from tests.client.redaction import PLACEHOLDER
from tests.client.refusal import refused
from tests.client.transport import ApiError, StaticToken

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


def _error_text(error: ApiError) -> str:
    """Everything of a refusal that the client keeps: the body's code and detail, and the
    headers. The client has already masked every registered secret and anything shaped like a
    token in them, so a secret the server echoed shows here as the placeholder, not as itself."""
    return f"{error} {error.code} {error.detail} {dict(error.headers)}"


def test_login_returns_a_15_minute_token_for_the_user_and_me_returns_the_caller(
    skyhaul: Skyhaul,
) -> None:
    credentials = skyhaul.credentials(skyhaul.add_user(Role.DISPATCHER))

    result = skyhaul.sessions.anonymous().auth.login(credentials.email, credentials.password)

    token = skyhaul.redactor.secret(result.access_token.get_secret_value())
    # Read, not verified: the signature and the claims' rules are the unit tests'.
    claims = jwt.decode(token.reveal(), options={"verify_signature": False})
    assert set(claims) == CLAIMS
    assert (claims["sub"], claims["role"]) == (result.user.id, "dispatcher")
    assert claims["exp"] - claims["iat"] == result.expires_in == TOKEN_TTL_S
    me = skyhaul.sessions.acting_with(StaticToken(token)).users.me()
    assert me == result.user
    with skyhaul.database() as db:
        stored = db.scalar(select(User.password_hash).where(User.id == uuid.UUID(me.id)))
    assert stored is not None
    assert stored.startswith("$argon2id$")
    assert credentials.password.reveal() not in stored


def test_a_wrong_password_and_an_unknown_email_get_the_same_401_and_bad_input_is_422(
    skyhaul: Skyhaul,
) -> None:
    """Same work on both paths and no hashing of bad input: test_login_units.py."""
    email = skyhaul.add_user(Role.VIEWER)
    auth = skyhaul.sessions.anonymous().auth

    with refused(401) as wrong:
        auth.login(email, skyhaul.redactor.secret("not-the-password"))
    with refused(401) as unknown:
        auth.login(_new_email(), skyhaul.redactor.secret("whatever-x"))

    assert (wrong.value.code, wrong.value.detail) == (unknown.value.code, unknown.value.detail)
    for password in ("", "x" * 1025):
        with refused(422, "validation_failed") as invalid:
            auth.login(email, skyhaul.redactor.secret(password))
        assert invalid.value.fields == ("password",)


def test_login_answers_429_with_retry_after_after_5_tries_of_one_email_and_audits_each_try(
    skyhaul: Skyhaul,
) -> None:
    credentials = skyhaul.credentials(skyhaul.add_user(Role.VIEWER))
    wrong = skyhaul.redactor.secret(secrets.token_urlsafe(12))
    auth = skyhaul.sessions.anonymous().auth
    first_id = _last_audit_id(skyhaul)

    for _ in range(PER_EMAIL):
        with refused(401, "invalid_credentials"):
            auth.login(credentials.email, wrong)
    with refused(429, "rate_limited") as limited:
        auth.login(credentials.email, credentials.password)

    assert int(limited.value.headers["retry-after"]) > 0
    entries = _audit_since(skyhaul, first_id, "auth.login")
    assert [entry.outcome for entry in entries] == ["failure"] * PER_EMAIL + ["denied"]
    text = repr([(entry.data, entry.target_id) for entry in entries])
    assert credentials.password.reveal() not in text
    assert wrong.reveal() not in text
    assert all(entry.data.get("request_id") for entry in entries)


def test_login_answers_429_after_20_tries_from_one_address_across_emails(
    skyhaul: Skyhaul,
) -> None:
    wrong = skyhaul.redactor.secret(secrets.token_urlsafe(12))
    auth = skyhaul.sessions.anonymous().auth
    first_id = _last_audit_id(skyhaul)

    for _ in range(PER_ADDRESS):
        with refused(401, "invalid_credentials"):
            auth.login(_new_email(), wrong)
    with refused(429, "rate_limited") as limited:
        auth.login(_new_email(), wrong)

    assert int(limited.value.headers["retry-after"]) > 0
    entries = _audit_since(skyhaul, first_id, "auth.login")
    assert [entry.outcome for entry in entries] == ["failure"] * PER_ADDRESS + ["denied"]
    assert wrong.reveal() not in repr([entry.data for entry in entries])


def test_a_tampered_token_is_401_and_a_demotion_or_deactivation_applies_to_the_next_request(
    skyhaul: Skyhaul,
) -> None:
    admin = skyhaul.actor(Role.ADMIN)
    token = admin.token.bearer().reveal()
    tampered = token[:-2] + ("BB" if token.endswith("AA") else "AA")

    with refused(401, "unauthorized"):
        skyhaul.sessions.acting_with(StaticToken(skyhaul.redactor.secret(tampered))).users.list()
    admin.api.users.list()
    with skyhaul.database() as db:
        db.get_one(User, uuid.UUID(admin.user.id)).role = Role.VIEWER
        db.commit()
    with refused(403, "forbidden"):
        admin.api.users.list()
    assert admin.api.drones.list().status_code == 200
    with skyhaul.database() as db:
        db.get_one(User, uuid.UUID(admin.user.id)).is_active = False
        db.commit()
    deactivated = admin.api.drones.list()
    assert deactivated.status_code == 401
    assert deactivated.error == "unauthorized"


def test_an_unknown_user_is_404_and_the_visitor_role_is_never_assigned(skyhaul: Skyhaul) -> None:
    # ADR 0019: visitor users come only from POST /auth/visitor; /users takes a StaffRole.
    admin, viewer = skyhaul.actor(Role.ADMIN), skyhaul.actor(Role.VIEWER)
    password = skyhaul.redactor.secret(secrets.token_urlsafe(16))

    with refused(404, "not_found"):
        admin.api.users.update(str(uuid.uuid4()), role=StaffRole.VIEWER)
    with refused(422, "validation_failed") as created:
        admin.api.users.create(_new_email(), password, StaffRole.VIEWER, body={"role": "visitor"})
    with refused(422, "validation_failed") as updated:
        admin.api.users.update(viewer.user.id, body={"role": "visitor"})

    assert "role" in created.value.fields
    assert "role" in updated.value.fields
    assert viewer.api.users.me().role == "viewer"


def test_user_admin_actions_are_audited_with_their_request_and_listed_newest_first(
    skyhaul: Skyhaul,
) -> None:
    admin = skyhaul.actor(Role.ADMIN)
    email = _new_email()
    password = skyhaul.redactor.secret(secrets.token_urlsafe(16))

    skyhaul.log.clear()
    created = admin.api.users.create(email, password, StaffRole.VIEWER)
    (create_request,) = skyhaul.log.correlation_ids
    with refused(409, "email_taken"):
        admin.api.users.create(email, password, StaffRole.VIEWER)
    skyhaul.log.clear()
    updated = admin.api.users.update(created.id, role=StaffRole.DISPATCHER, is_active=False)
    (update_request,) = skyhaul.log.correlation_ids

    assert (updated.role, updated.is_active) == ("dispatcher", False)
    with skyhaul.database() as db:
        statement = select(AuditEntry).where(AuditEntry.target_id == created.id)
        entries = {entry.action: entry for entry in db.scalars(statement)}
    assert {str(entry.actor_user_id) for entry in entries.values()} == {admin.user.id}
    assert entries["user.create"].data["request_id"] == create_request
    assert entries["user.update"].data["request_id"] == update_request
    assert password.reveal() not in repr(entries["user.create"].data)
    page = admin.api.audit.list(limit=5)
    assert len(page.items) == 5
    assert (page.items[0].action, page.items[0].target_id) == ("user.update", created.id)


def test_no_token_or_password_reaches_the_logs_or_an_error_body(
    skyhaul: Skyhaul, caplog: pytest.LogCaptureFixture
) -> None:
    viewer = skyhaul.actor(Role.VIEWER)
    token = viewer.token.bearer().reveal()
    wrong = skyhaul.redactor.secret(secrets.token_urlsafe(16))
    caplog.set_level(logging.DEBUG)
    bad_token = StaticToken(skyhaul.redactor.secret(token + "x"))

    with refused(401) as login:
        skyhaul.sessions.anonymous().auth.login(viewer.credentials.email, wrong)
    with refused(403) as audit:
        viewer.api.audit.list()
    with refused(401) as tampered:
        skyhaul.sessions.acting_with(bad_token).users.list()
    register = viewer.api.drones.register("ab-d001", "Test drone", GeoPoint(lat=0, lon=0))
    assert register.status_code == 403
    assert viewer.api.drones.list().status_code == 200

    bodies = [_error_text(caught.value) for caught in (login, audit, tampered)]
    bodies.append(str(register))  # its error, detail and headers
    assert not [body for body in bodies if PLACEHOLDER in body]
    logged = caplog.text + "".join(r.getMessage() + repr(r.__dict__) for r in caplog.records)
    for text in (logged, *bodies):
        assert token not in text
        assert viewer.credentials.password.reveal() not in text
        assert wrong.reveal() not in text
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

    with refused(409, "last_admin"):
        admin.api.users.update(admin.user.id, role=StaffRole.DISPATCHER)
    with refused(409, "last_admin"):
        admin.api.users.update(admin.user.id, is_active=False)
    skyhaul.add_user(Role.ADMIN)

    assert admin.api.users.update(admin.user.id, role=StaffRole.VIEWER).role == "viewer"
