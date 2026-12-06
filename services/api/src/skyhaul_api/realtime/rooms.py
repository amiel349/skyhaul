"""Socket.IO rooms (ADR 0014 as amended by ADR 0019). The server picks every room; clients
cannot name one.

- Staff sockets join ``all`` plus ``role:<role>``, and an admin with a live sandbox also
  ``ns:<namespace>`` of it (#111). A visitor socket joins ``ns:<namespace>`` of their sandbox
  and nothing else.
- An event of a sandbox namespace (``sb`` prefix) goes to ``ns:<namespace>`` only, never to
  ``all`` or a role room: no staff member gets another user's sandbox events. Every other
  event goes to ``ns:<namespace>`` (which nobody joins) and the rule's staff rooms.
- Every event name has a rule in ``EVENT_ROOMS``. The rule names the payload field the
  namespace comes from (``drone_id``, whose prefix is the namespace, or an explicit
  ``namespace``), and the staff rooms that also get it. Payloads come from the ingestor and
  the API over Redis, never from a client, so the field is trusted server data; it is still
  validated, and an event whose namespace cannot be derived is dropped and logged, never
  broadcast.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Final

from skyhaul_contracts.topology import DRONE_ID_RE
from skyhaul_fleet_core.commands import COMMAND_UPDATED
from skyhaul_fleet_core.missions import ALERT_REMOVED
from skyhaul_fleet_core.models import NAMESPACE_SQL_PATTERN, Role
from skyhaul_fleet_core.namespaces import is_reserved

from skyhaul_api.tenancy import Principal, is_staff

log = logging.getLogger(__name__)

ALL_ROOM: Final = "all"
NAMESPACE_RE: Final = re.compile(NAMESPACE_SQL_PATTERN)


def role_room(role: Role) -> str:
    return f"role:{role.value}"


def namespace_room(namespace: str) -> str:
    return f"ns:{namespace}"


def rooms_for(principal: Principal) -> list[str] | None:
    """The rooms a socket joins at connect, or ``None`` for a visitor without a sandbox (the
    socket refuses them). The branch is on the role, never on ``namespace is None``."""
    if is_staff(principal.role):
        own = [] if principal.namespace is None else [namespace_room(principal.namespace)]
        return [ALL_ROOM, role_room(principal.role), *own]
    if principal.namespace is None:
        return None
    return [namespace_room(principal.namespace)]


@dataclass(frozen=True)
class RoomRule:
    """``field`` of the payload gives the namespace; ``staff`` rooms get the event too."""

    field: str
    staff: tuple[str, ...] = (ALL_ROOM,)


BY_DRONE: Final = RoomRule("drone_id")
EVENT_ROOMS: Final[dict[str, RoomRule]] = {
    "drone.state": BY_DRONE,
    "mission.updated": BY_DRONE,
    "mission.removed": BY_DRONE,
    "alert.raised": BY_DRONE,
    "alert.updated": BY_DRONE,
    # Carries no drone; the API sends one event per namespace with the field set.
    ALERT_REMOVED: RoomRule("namespace"),
    # The Sandbox itself, which names its namespace.
    "sandbox.updated": RoomRule("namespace"),
    # Of the staff, only roles that may send commands see their replies.
    COMMAND_UPDATED: RoomRule("drone_id", (role_room(Role.DISPATCHER), role_room(Role.ADMIN))),
}


def drone_namespace(drone_id: str) -> str | None:
    """The namespace of a drone id (the part before the first ``-``), or ``None``."""
    if not DRONE_ID_RE.fullmatch(drone_id):
        return None
    namespace = drone_id.split("-", 1)[0]
    return namespace if NAMESPACE_RE.fullmatch(namespace) else None


def event_namespace(rule: RoomRule, data: dict[str, Any]) -> str | None:
    value = data.get(rule.field)
    if not isinstance(value, str):
        return None
    if rule.field == "drone_id":
        return drone_namespace(value)
    return value if NAMESPACE_RE.fullmatch(value) else None


def route(raw: bytes | str) -> tuple[str, dict[str, Any], tuple[str, ...]] | None:
    """``(event, data, rooms)`` for a ``{"event", "data"}`` message from Redis, or ``None``
    (logged) for anything malformed, an unknown event name or an event without a room."""
    try:
        message = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        log.warning("dropped an undecodable event")
        return None
    if not isinstance(message, dict) or set(message) != {"event", "data"}:
        log.warning("dropped an event without exactly event and data")
        return None
    event, data = message["event"], message["data"]
    rule = EVENT_ROOMS.get(event) if isinstance(event, str) else None
    if rule is None or not isinstance(data, dict):
        log.warning("dropped an unknown or malformed event")
        return None
    namespace = event_namespace(rule, data)
    if namespace is None:
        log.warning("dropped an event without a namespace", extra={"event": event})
        return None
    staff = () if is_reserved(namespace) else rule.staff
    return event, data, (namespace_room(namespace), *staff)
