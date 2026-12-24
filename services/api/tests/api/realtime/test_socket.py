"""Socket.IO ``/fleet`` over the served app (#29, #83, #111): the connect's refusals, the rooms
the server assigns (``all`` and ``role:<role>`` for staff, ``ns:<namespace>`` for a sandbox's
owner), client events ignored, the expiry sweep, and a restart moving a socket to the new
sandbox's room. Moved from the integration folder in phase 4 of
docs/architecture/test-architecture.md; the connect race (#83) stays in integration
(``test_socket_recheck.py``), which calls the re-check itself.

Every socket signs in through the API: a staff user through ``/auth/login``, a visitor
through ``/auth/visitor``. No ingestor runs here, so the events the fan-out routes are
published on its Redis channel as the ingestor would (``skyhaul.publish``).

Nothing sleeps or polls. To prove that an event did not arrive, a test publishes a fence
after it and waits for the fence: the fan-out is one thread reading one channel in order, and
each socket delivers in order, so whatever was published before the fence and has not arrived
with it never will."""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import Any

import pytest
from api_environment.skyhaul import Skyhaul, SkyhaulWithClock, SkyhaulWithSandboxes
from skyhaul_fleet_core.models import Role, SandboxState

from tests.client.actor import Actor
from tests.client.client import VisitorSession
from tests.client.events.listener import EventListener

pytestmark = pytest.mark.integration

ALL_EVENTS = (
    "drone.state",
    "alert.raised",
    "alert.updated",
    "alert.removed",
    "mission.updated",
    "command.updated",
)
FLEET_EVENTS = frozenset(ALL_EVENTS) - {"command.updated"}
SANDBOX_UPDATED = "sandbox.updated"
STAFF_ROLES = (Role.VIEWER, Role.DISPATCHER, Role.ADMIN)
TOKEN_TTL = timedelta(minutes=15)  # an access token's life (ADR 0007)


def _staff_namespace() -> str:
    """A namespace of the fleet outside the sandboxes, this test's own."""
    return f"rt{secrets.token_hex(3)}"


def _drone(namespace: str) -> str:
    return f"{namespace}-d001"


def _marker() -> str:
    """An id that the events of one publish carry, to tell them from every other's."""
    return str(uuid.uuid4())


def _moment(marker: str) -> str:
    """A time made from ``marker``: ``sandbox.updated`` has no field for an id."""
    return datetime.fromtimestamp(uuid.UUID(marker).int % 2**31, UTC).isoformat()


def _carries(marker: str) -> Callable[[Mapping[str, Any]], bool]:
    return lambda data: not {marker, _moment(marker)}.isdisjoint(_strings(data))


def _strings(value: object) -> Iterator[str]:
    """Every string in ``value``, however deep."""
    inside = value.values() if isinstance(value, Mapping) else value
    if isinstance(inside, str):
        yield inside
    elif isinstance(inside, Iterable):
        for item in inside:
            yield from _strings(item)


def _data(event: str, namespace: str, marker: str) -> dict[str, object]:
    """A payload of the contract with ``marker`` in it. ``alert.removed`` and ``sandbox.updated``
    name their namespace, the rest a drone of it."""
    drone, at = _drone(namespace), _moment(marker)
    payloads: dict[str, dict[str, object]] = {
        "drone.state": {
            "drone_id": drone,
            "state": {
                **dict.fromkeys(("flight_state", "armed", "battery_pct", "est_remaining_s")),
                **dict.fromkeys(("position", "target", "last_heartbeat_at", "last_seen_at", "ts")),
                "link": "UP",
                "cruise_mps": 10,
                "mission_id": marker,
            },
        },
        "alert.removed": {"ids": [marker], "namespace": namespace},
        "mission.updated": {
            **{"id": marker, "drone_id": drone, "state": "ACTIVE", "waypoints": []},
            **{"correlation_id": marker, "created_by": marker, "created_at": at},
            **dict.fromkeys(("name", "started_at", "ended_at", "failure_reason")),
            **dict.fromkeys(("waypoint_index", "progress_pct")),
        },
        "command.updated": {
            **{"id": marker, "drone_id": drone, "type": "ARM", "payload": {}, "status": "SENT"},
            **{"correlation_id": marker, "requested_by": marker, "created_at": at, "late": False},
            **dict.fromkeys(("mission_id", "nack_reason", "nack_detail", "sent_at", "replied_at")),
        },
        SANDBOX_UPDATED: {
            **{"namespace": namespace, "state": "RUNNING", "drone_count": 1},
            **{"drone_ids": [drone], "patrols": False, "idle_expires_at": at, "error": None},
        },
    }
    alert = {
        **{"id": marker, "drone_id": drone, "code": "LOW_BATTERY", "severity": "WARNING"},
        **{"message": "Low battery", "source": "DRONE", "raised_at": at},
        **dict.fromkeys(("value", "acknowledged_by", "acknowledged_at", "cleared_at")),
    }
    return payloads.get(event, alert)


def _publish_all(skyhaul: Skyhaul, namespace: str, marker: str, *, sandbox: bool = False) -> None:
    for event in (*ALL_EVENTS, SANDBOX_UPDATED) if sandbox else ALL_EVENTS:
        skyhaul.events.publish(event, _data(event, namespace, marker))


def _fence(skyhaul: Skyhaul, listeners: Mapping[EventListener, str]) -> None:
    """One ``drone.state`` per namespace, and each listener waits for its own namespace's:
    every event published earlier has then arrived or never will."""
    marker = _marker()
    for namespace in set(listeners.values()):
        skyhaul.events.publish("drone.state", _data("drone.state", namespace, marker))
    for listener, namespace in listeners.items():
        listener.wait_for(
            "drone.state",
            _drone(namespace),
            _carries(marker),
            description=f"the fence of {namespace}",
        )


def _seen(listener: EventListener, namespace: str, marker: str) -> list[str]:
    """The names of the events with ``marker`` that ``listener`` got of ``namespace``."""
    names = (*ALL_EVENTS, SANDBOX_UPDATED)
    return sorted(
        name for name in names for _ in listener.arrived(name, _drone(namespace), _carries(marker))
    )


def _token(who: Actor | VisitorSession) -> dict[str, str]:
    """The connect's ``auth``: the session's access token."""
    return {"token": who.token.bearer().reveal()}


@pytest.mark.parametrize(
    ("auth", "query"),
    [
        ("none", ""),
        ("forged", ""),
        ("none", "?token={valid}"),
        ("valid", "?token={valid}"),
    ],
    ids=["no-token", "invalid", "query-only", "query-and-auth"],
)
def test_connect_is_refused_without_a_valid_token_in_the_auth_payload(
    skyhaul: Skyhaul, auth: str, query: str
) -> None:
    valid = _token(skyhaul.new_actor(Role.ADMIN))["token"]
    sent = {"none": None, "forged": {"token": "not-a-jwt"}, "valid": {"token": valid}}[auth]

    assert skyhaul.events.refusal(sent, query.format(valid=valid)) == "unauthorized"


def test_an_expired_token_is_refused_with_token_expired(
    skyhaul_with_clock: SkyhaulWithClock,
) -> None:
    skyhaul = skyhaul_with_clock
    admin = skyhaul.new_actor(Role.ADMIN)

    skyhaul.clock.advance((TOKEN_TTL + timedelta(seconds=5)).total_seconds())

    assert skyhaul.events.refusal(_token(admin)) == "token_expired"


def test_a_disabled_user_cannot_connect(skyhaul: Skyhaul) -> None:
    dispatcher = skyhaul.new_actor(Role.DISPATCHER)

    admin = skyhaul.new_actor(Role.ADMIN).api
    assert admin.users.deactivate(dispatcher.user.id).status_code == HTTPStatus.OK

    assert skyhaul.events.refusal(_token(dispatcher)) == "unauthorized"


def test_a_visitor_without_a_sandbox_is_refused_with_sandbox_required(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    visitor = skyhaul_with_sandboxes.new_visitor()

    assert skyhaul_with_sandboxes.events.refusal(_token(visitor)) == "sandbox_required"


def test_a_sandbox_reaches_only_its_owner_and_staff_get_the_fleet_outside_sandboxes(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    """#111: no staff socket gets another user's sandbox events (sandbox.updated and
    alert.removed included); an admin gets their own sandbox's in its room."""
    skyhaul = skyhaul_with_sandboxes
    visitor_a, visitor_b = skyhaul.new_visitor(), skyhaul.new_visitor()
    admin, dispatcher, viewer = (skyhaul.new_actor(role) for role in reversed(STAFF_ROLES))
    ns_a, ns_b, ns_c = (
        skyhaul.seed.add_sandbox(owner.user.id, SandboxState.RUNNING).namespace
        for owner in (visitor_a, visitor_b, admin)
    )
    staff = _staff_namespace()
    every = [_drone(namespace) for namespace in (ns_a, ns_b, ns_c, staff)]
    a, b = skyhaul.events.listen(visitor_a, *every), skyhaul.events.listen(visitor_b, *every)
    of_admin, of_dispatcher, of_viewer = (
        skyhaul.events.listen(who, *every) for who in (admin, dispatcher, viewer)
    )
    of = {namespace: _marker() for namespace in (ns_a, ns_b, ns_c, staff)}

    for namespace, marker in of.items():
        # sandbox.updated names a sandbox by contract, so none is published for the fleet's own.
        _publish_all(skyhaul, namespace, marker, sandbox=namespace != staff)
    _fence(
        skyhaul,
        {a: ns_a, b: ns_b, of_admin: staff, of_dispatcher: staff, of_viewer: staff},
    )

    events = sorted((*ALL_EVENTS, SANDBOX_UPDATED))
    # Each sandbox owner: every event of their own namespace (command replies too).
    assert _seen(a, ns_a, of[ns_a]) == events
    assert _seen(b, ns_b, of[ns_b]) == events
    assert _seen(of_admin, ns_c, of[ns_c]) == events
    # Staff: the fleet outside the sandboxes, command replies to dispatchers and admins only.
    assert _seen(of_admin, staff, of[staff]) == sorted(ALL_EVENTS)
    assert _seen(of_dispatcher, staff, of[staff]) == sorted(ALL_EVENTS)
    assert set(_seen(of_viewer, staff, of[staff])) == FLEET_EVENTS
    # Nobody gets a sandbox that is not their own, nor visitors the fleet.
    owned = {a: ns_a, b: ns_b, of_admin: ns_c, of_dispatcher: None, of_viewer: None}
    for listener, own in owned.items():
        for namespace in (ns_a, ns_b, ns_c):
            if namespace != own:
                assert _seen(listener, namespace, of[namespace]) == [], (own, namespace)
    assert _seen(a, staff, of[staff]) == _seen(b, staff, of[staff]) == []


def test_events_reach_rooms_by_role_and_commands_only_dispatchers_and_admins(
    skyhaul: Skyhaul,
) -> None:
    staff = _staff_namespace()
    listeners = {
        role: skyhaul.events.listen(skyhaul.new_actor(role), _drone(staff)) for role in STAFF_ROLES
    }
    marker = _marker()

    _publish_all(skyhaul, staff, marker)
    _fence(skyhaul, dict.fromkeys(listeners.values(), staff))

    assert set(_seen(listeners[Role.VIEWER], staff, marker)) == FLEET_EVENTS
    assert _seen(listeners[Role.DISPATCHER], staff, marker) == sorted(ALL_EVENTS)
    assert _seen(listeners[Role.ADMIN], staff, marker) == sorted(ALL_EVENTS)
    # The payload is passed through as is (the REST shape the producer wrote).
    (raised,) = listeners[Role.VIEWER].arrived("alert.raised", _drone(staff), _carries(marker))
    assert raised.data == _data("alert.raised", staff, marker)


def test_client_events_are_ignored_and_a_viewer_cannot_join_the_command_rooms(
    skyhaul: Skyhaul,
) -> None:
    staff = _staff_namespace()
    viewer = skyhaul.events.listen(skyhaul.new_actor(Role.VIEWER), _drone(staff))
    for room in ("role:dispatcher", "role:admin", "ns:sbother"):
        viewer.emit("join", {"room": room})
        viewer.emit("join_room", room)
        viewer.emit("enter_room", room)
    viewer.emit("command.updated", {"forged": True})
    marker = _marker()
    # A payload naming a room does not redirect the emit either.
    command = {**_data("command.updated", staff, marker), "room": "all", "to": "all"}

    skyhaul.events.publish("command.updated", command)
    skyhaul.events.publish("drone.state", _data("drone.state", staff, marker))
    _fence(skyhaul, {viewer: staff})

    assert _seen(viewer, staff, marker) == ["drone.state"]
    assert viewer.arrived("command.updated", _drone(staff)) == ()
    assert viewer.connected  # the server ignored the events, it did not crash


def test_the_sweep_disconnects_expired_tokens_and_disabled_users(
    skyhaul_with_sweep: SkyhaulWithClock,
) -> None:
    skyhaul = skyhaul_with_sweep
    staff = _staff_namespace()
    short = skyhaul.events.listen(skyhaul.new_actor(Role.VIEWER), _drone(staff))
    short.allow_disconnect()
    # The rest sign in ten minutes later, so their tokens outlive the first one.
    skyhaul.clock.advance(timedelta(minutes=10).total_seconds())
    admin = skyhaul.new_actor(Role.ADMIN)
    disabled_user = skyhaul.new_actor(Role.DISPATCHER)
    disabled = skyhaul.events.listen(disabled_user, _drone(staff))
    disabled.allow_disconnect()
    steady = skyhaul.events.listen(skyhaul.new_actor(Role.VIEWER), _drone(staff))

    assert admin.api.users.deactivate(disabled_user.user.id).status_code == HTTPStatus.OK
    skyhaul.clock.advance(timedelta(minutes=5, seconds=1).total_seconds())  # past the first

    short.wait_disconnected()
    disabled.wait_disconnected()
    assert steady.connected
    # A reconnect authenticates again.
    assert skyhaul.events.refusal(_token(disabled_user)) == "unauthorized"


def test_new_simulation_disconnects_the_visitors_socket_and_it_rejoins_the_new_room(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    """The real disconnect (#83 helper, #85 caller): a restart ends the socket's room."""
    skyhaul = skyhaul_with_sandboxes
    visitor = skyhaul.new_visitor()
    old = visitor.api.sandbox.start(drone_count=1).data.namespace
    skyhaul.sandboxes.settle()
    first = skyhaul.events.listen(visitor, _drone(old))
    first.allow_disconnect()

    new = visitor.api.sandbox.start(drone_count=1).data.namespace

    first.wait_disconnected()
    skyhaul.sandboxes.settle()
    second = skyhaul.events.listen(visitor, _drone(old), _drone(new))
    of_old, of_new = _marker(), _marker()
    _publish_all(skyhaul, old, of_old)
    _publish_all(skyhaul, new, of_new)
    _fence(skyhaul, {second: new})
    assert _seen(second, new, of_new) == sorted(ALL_EVENTS)
    assert _seen(second, old, of_old) == []


def test_an_admins_socket_follows_their_own_start_and_restart_without_a_disconnect(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
) -> None:
    """#111: an admin's socket is moved, never disconnected: from no sandbox room into the
    first one, then into the restart's, and it gets every sandbox.updated of their own runs
    (STARTING included) and nothing of the old room afterwards."""
    skyhaul = skyhaul_with_sandboxes
    admin = skyhaul.new_actor(Role.ADMIN)
    listener = skyhaul.events.listen(admin, every_sandbox=True)
    first = admin.api.sandbox.start(drone_count=1).data.namespace
    skyhaul.sandboxes.settle()
    second = admin.api.sandbox.start(drone_count=1).data.namespace
    skyhaul.sandboxes.settle()

    late = _marker()
    _publish_all(skyhaul, first, late)
    # Sandbox events reach only ns:<second>: this times out unless the socket moved there.
    _fence(skyhaul, {listener: second})

    assert listener.connected
    assert _seen(listener, first, late) == []

    # Every sandbox.updated it got, of any sandbox, in order: their own two runs only.
    assert [(e.data["namespace"], e.data["state"]) for e in listener.received(SANDBOX_UPDATED)] == [
        (first, "STARTING"),
        (first, "RUNNING"),
        (first, "STOPPING"),
        (first, "STOPPED"),
        (second, "STARTING"),
        (second, "RUNNING"),
    ]
