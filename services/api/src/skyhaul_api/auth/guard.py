"""The ``before_request`` guard: default deny, authentication and the permission check.

A route without ``@require`` or ``@public`` is refused. A protected route needs a valid
bearer token whose user exists and is active; the role is read from the database row, so
a role change or deactivation applies to the very next request. The principal, with a
visitor's namespace, is built here once per request (``skyhaul_api.tenancy``), and a
request by a ``sandbox:use`` holder (visitor or admin) counts as sandbox activity, unless the
app marks it as automatic (``X-Skyhaul-Automatic: 1``, issue 123). A
``@sandbox_only`` route is 404 for everyone while sandboxes are off.
"""

from __future__ import annotations

import logging

from flask import Flask, current_app, g, request
from skyhaul_fleet_core.models import User

from skyhaul_api.audit.service import record_now
from skyhaul_api.auth.permissions import (
    ANY_USER,
    PUBLIC,
    Permission,
    access_of,
    has_permission,
    is_sandbox_only,
)
from skyhaul_api.auth.tokens import InvalidTokenError, verify_token
from skyhaul_api.clock import utcnow
from skyhaul_api.config import Config
from skyhaul_api.database import db
from skyhaul_api.errors import ApiError
from skyhaul_api.sandbox import SANDBOX_KEY
from skyhaul_api.tenancy import Principal, principal_for

log = logging.getLogger(__name__)

BEARER = "Bearer "
AUTOMATIC_HEADER = "X-Skyhaul-Automatic"
"""Set by the web app on the reads it makes by itself, such as the resync after a reconnect
or a token refresh: they are not the owner's activity. A client can only opt out of keeping
its own sandbox alive with it."""


def principal() -> Principal:
    current: Principal = g.principal
    return current


def init_guard(app: Flask) -> None:
    app.before_request(_guard)


def _guard() -> None:
    if request.endpoint is None:
        return  # no route matched: the 404 or 405 follows
    view = current_app.view_functions.get(request.endpoint)
    if is_sandbox_only(view) and not _config().sandbox_enabled:
        raise ApiError(404, "not_found", "The resource does not exist.")
    access = access_of(view)
    if access is None:
        log.error("route %s has neither @require nor @public; refused", request.endpoint)
        raise ApiError(403, "forbidden", "The role lacks the permission.")
    if access == PUBLIC:
        return
    user = _authenticate()
    current = principal_for(user)
    g.principal = current
    if access != ANY_USER and not has_permission(user.role, Permission(access)):
        _audit_denied(user, access)
        raise ApiError(403, "forbidden", "The role lacks the permission.")
    if current.namespace is not None and request.headers.get(AUTOMATIC_HEADER) != "1":
        _record_activity(user)


def _record_activity(user: User) -> None:
    """An authenticated request by a sandbox owner (a visitor, or an admin since #111) keeps
    their RUNNING sandbox alive (ADR 0019). An open socket does not count, and neither do the
    app's own automatic reads, so a forgotten tab expires. A demoted admin has no principal
    namespace and a disabled one is refused, so their sandbox idles out."""
    manager = current_app.extensions.get(SANDBOX_KEY)
    if manager is not None and _config().sandbox_enabled:
        manager.touch(user.id)


def _authenticate() -> User:
    header = request.headers.get("Authorization", "")
    if not header.startswith(BEARER):
        raise _unauthorized()
    try:
        user_id = verify_token(header.removeprefix(BEARER).strip(), _secret(), utcnow())
    except InvalidTokenError:
        raise _unauthorized() from None
    user = db().get(User, user_id)
    if user is None or not user.is_active:
        raise _unauthorized()
    return user


def _audit_denied(user: User, permission: str) -> None:
    rule = request.url_rule.rule if request.url_rule else request.path
    record_now(
        action="permission.denied",
        outcome="denied",
        actor=user.id,
        data={"route": f"{request.method} {rule}", "permission": permission},
    )


def _secret() -> str:
    return _config().jwt_secret


def _config() -> Config:
    config: Config = current_app.extensions["skyhaul.config"]
    return config


def _unauthorized() -> ApiError:
    return ApiError(401, "unauthorized", "Authentication is required.")
