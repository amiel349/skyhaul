"""Permissions per role, and the route markers ``@require`` and ``@public`` (ADR 0011).

The markers only label a view. The guard (``skyhaul_api.auth.guard``) reads the label before
every request and refuses a route that has none: default deny.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum
from typing import Final

from skyhaul_fleet_core.models import Role

ACCESS_ATTR: Final = "_skyhaul_access"
SANDBOX_ONLY_ATTR: Final = "_skyhaul_sandbox_only"
PUBLIC: Final = "public"
ANY_USER: Final = "any"


class Permission(StrEnum):
    FLEET_READ = "fleet:read"
    MISSION_READ = "mission:read"
    ALERT_READ = "alert:read"
    COMMAND_SEND = "command:send"
    MISSION_WRITE = "mission:write"
    ALERT_ACK = "alert:ack"
    ALERT_REMOVE = "alert:remove"
    MISSION_REMOVE = "mission:remove"
    DRONE_ADMIN = "drone:admin"
    USER_ADMIN = "user:admin"
    AUDIT_READ = "audit:read"
    SANDBOX_USE = "sandbox:use"
    LOGS_READ = "logs:read"
    FEEDBACK_READ = "feedback:read"
    FEEDBACK_DELETE = "feedback:delete"


_VIEWER = frozenset({Permission.FLEET_READ, Permission.MISSION_READ, Permission.ALERT_READ})
_DISPATCHER = _VIEWER | {
    Permission.COMMAND_SEND,
    Permission.MISSION_WRITE,
    Permission.ALERT_ACK,
    Permission.ALERT_REMOVE,
    Permission.MISSION_REMOVE,
}
# An admin may also run a sandbox of their own (#111). Like all staff they see no other
# user's sandbox (``skyhaul_api.tenancy``); /sandbox and faults act only on their own.
# ``logs:read`` (the command and mission event logs, ADR 0024) is the admin's only, and so
# are reading and deleting feedback (issue 230). Sending feedback needs only a sign-in.
_ADMIN = _DISPATCHER | {
    Permission.DRONE_ADMIN,
    Permission.USER_ADMIN,
    Permission.AUDIT_READ,
    Permission.SANDBOX_USE,
    Permission.LOGS_READ,
    Permission.FEEDBACK_READ,
    Permission.FEEDBACK_DELETE,
}
# Not nested with the staff roles (ADR 0019): the dispatcher's writes, inside the visitor's own
# namespace only (``skyhaul_api.tenancy``), plus their sandbox. Never an admin-only permission.
_VISITOR = _DISPATCHER | {Permission.SANDBOX_USE}

ROLE_PERMISSIONS: Final[dict[Role, frozenset[Permission]]] = {
    Role.VIEWER: _VIEWER,
    Role.DISPATCHER: _DISPATCHER,
    Role.ADMIN: _ADMIN,
    Role.VISITOR: _VISITOR,
}


def role_permission_table() -> dict[str, list[str]]:
    """The contract's ``x-role-permissions``: each role's full list, in ``Permission`` order."""
    return {
        role.value: [p.value for p in Permission if p in ROLE_PERMISSIONS[role]] for role in Role
    }


def has_permission(role: Role, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[role]


def require[F: Callable[..., object]](permission: Permission | None = None) -> Callable[[F], F]:
    """Needs a valid token, and ``permission`` unless it is ``None`` (any signed-in user)."""

    def mark(view: F) -> F:
        setattr(view, ACCESS_ATTR, permission.value if permission else ANY_USER)
        return view

    return mark


def public[F: Callable[..., object]](view: F) -> F:
    """No token needed."""
    setattr(view, ACCESS_ATTR, PUBLIC)
    return view


def sandbox_only[F: Callable[..., object]](view: F) -> F:
    """While sandboxes are off (``SANDBOX_ENABLED=false``) the guard answers 404 before any
    authentication, so the route looks like an unknown path to every caller."""
    setattr(view, SANDBOX_ONLY_ATTR, True)
    return view


def is_sandbox_only(view: Callable[..., object] | None) -> bool:
    return getattr(view, SANDBOX_ONLY_ATTR, False) is True


def access_of(view: Callable[..., object] | None) -> str | None:
    """``public``, ``any``, a permission value, or ``None`` for an unmarked view."""
    value = getattr(view, ACCESS_ATTR, None)
    return value if isinstance(value, str) else None
