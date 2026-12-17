"""The namespace isolation walk (ADR 0019, #82, #111).

B is a visitor who owns a sandbox namespace with a drone, a mission (with an event), a live
alert, a removed alert, a command and a telemetry row. Every operation of the OpenAPI
contract has an entry in ``WALK`` that calls it as the caller against B's ids: 404 (or 403
where the caller's role lacks the permission), lists without B's rows, bulk removal that
neither counts nor touches B's alerts, and no response that mentions B at all. A contract
operation without an entry, or an entry without an operation, fails the walk.

The walk runs once per caller: a visitor A with a sandbox of their own (who must still see
their own rows), a visitor without a sandbox (who must see nothing), an admin with a sandbox
of their own and one without, a dispatcher and a viewer. Staff see the fleet outside the
sandboxes and, for an admin, their own sandbox, but never B's (#111). Sandboxes are on for the
walk, with a fake simulator, so ``POST /auth/visitor`` and the ``/sandbox`` paths run for
real. Sandbox rows and fleet rows are made here; visitor tokens are minted directly, staff
sign in. The ``/sandbox`` entries come last: a New simulation ends the caller's run and
deletes their rows, and must never touch B's.
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from api_support.skyhaul_client import Actor, SkyhaulClient
from flask import Flask
from skyhaul_api.auth.permissions import Permission, has_permission
from skyhaul_api.auth.sessions import access_claims
from skyhaul_api.auth.tokens import issue_for
from skyhaul_api.auth.visitors import visitor_email
from skyhaul_api.sandbox import area as geo
from skyhaul_fleet_core.models import (
    Alert,
    AlertCode,
    AlertSeverity,
    AlertSource,
    Command,
    CommandStatus,
    Drone,
    Mission,
    MissionEvent,
    MissionState,
    Role,
    Sandbox,
    SandboxState,
    Telemetry,
    User,
)
from skyhaul_fleet_core.namespaces import is_sandbox_drone
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from werkzeug.test import TestResponse

from .conftest import Sandboxes

pytestmark = pytest.mark.integration

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}
WAYPOINTS = [{"lat": 32.0, "lon": 34.8, "altitude_m": 30.0}]
PAGE = 200


@dataclass(frozen=True)
class Tenant:
    """A user and, if they own a sandbox, one of each namespaced resource in it."""

    user: User
    client: SkyhaulClient
    namespace: str | None = None
    drone: str = ""
    mission: str = ""
    alert: str = ""
    removed_alert: str = ""
    command: str = ""

    def ids(self) -> set[str]:
        values = (self.drone, self.mission, self.alert, self.removed_alert, self.command)
        return {v for v in values if v}

    def markers(self) -> set[str]:
        """Strings that must never appear in another user's responses."""
        return self.ids() | ({self.namespace} if self.namespace else set())


@dataclass(frozen=True)
class World:
    me: Tenant  # the caller
    other: Tenant  # B: never seen, never changed

    def may(self, permission: Permission) -> bool:
        return has_permission(self.me.user.role, permission)


Check = Callable[[World], None]
Call = Callable[[World], TestResponse]
Expect = Callable[[World, TestResponse], None]


def _seen(w: World, response: TestResponse) -> TestResponse:
    text = response.get_data(as_text=True)
    leaked = {marker for marker in w.other.markers() if marker in text}
    assert not leaked, f"{response.request.method} {response.request.path} mentions B"
    return response


def _missing(w: World, response: TestResponse) -> None:
    _seen(w, response)
    assert response.status_code == 404
    assert response.get_json()["error"] == "not_found"


def _forbidden(w: World, response: TestResponse) -> None:
    _seen(w, response)
    assert response.status_code == 403
    assert response.get_json()["error"] == "forbidden"


def _ok(w: World, response: TestResponse) -> None:
    _seen(w, response)
    assert response.status_code == 200


def _invalid(w: World, response: TestResponse) -> None:
    _seen(w, response)
    assert response.status_code == 422


def _stored(w: World, response: TestResponse) -> None:
    _seen(w, response)
    assert response.status_code == 201


def _gate(permission: Permission, call: Call, expect: Expect) -> Check:
    """``expect`` when the caller's role holds ``permission``, else 403."""

    def check(w: World) -> None:
        response = call(w)
        (expect if w.may(permission) else _forbidden)(w, response)

    return check


def _pages(w: World, fetch: Callable[[dict[str, str | int]], TestResponse]) -> list[Any]:
    """Every item of a list, page by page (staff lists hold the whole fleet)."""
    items: list[Any] = []
    query: dict[str, str | int] = {"limit": PAGE}
    while True:
        response = _seen(w, fetch(query))
        assert response.status_code == 200
        body = response.get_json()
        items += body["items"]
        if not body["next_cursor"]:
            return items
        query = {"limit": PAGE, "cursor": body["next_cursor"]}


def _listed(w: World, items: list[Any], own: str, drone_of: Callable[[Any], str]) -> None:
    """The caller's own rows, their own one among them; staff also the fleet outside the
    sandboxes, but no row of any sandbox not their own."""
    for item in items:
        if item["id"] in w.me.ids():
            continue
        assert w.me.user.role is not Role.VISITOR, f"a visitor sees {item['id']}"
        assert not is_sandbox_drone(drone_of(item)), f"staff see sandbox row {item['id']}"
    if own:
        assert own in {item["id"] for item in items}


def _empty(w: World, response: TestResponse) -> None:
    _seen(w, response)
    assert response.status_code == 200
    assert response.get_json()["items"] == []


def _quiet(w: World, response: TestResponse) -> None:
    """A path without namespaced data: whatever it answers, nothing of B."""
    _seen(w, response)


def _login_as_other(w: World) -> None:
    _quiet(w, w.me.client.auth.login(w.other.user.email, secrets.token_urlsafe(12)))


def _start_visitor_session(w: World) -> None:
    """A new visitor of their own: neither the caller nor B, and nothing of B in the body."""
    response = _seen(w, w.me.client.auth.start_visitor())
    assert response.status_code == 201
    user = response.get_json()["user"]
    assert user["role"] == "visitor"
    assert user["id"] not in {str(w.me.user.id), str(w.other.user.id)}


def _me(w: World) -> None:
    response = _seen(w, w.me.client.auth.me())
    assert response.get_json()["id"] == str(w.me.user.id)


def _list_drones(w: World) -> None:
    items = _pages(w, lambda query: w.me.client.fleet.get_fleet(query=query))
    _listed(w, items, w.me.drone, lambda item: str(item["id"]))


def _list_missions(w: World) -> None:
    items = _pages(w, lambda query: w.me.client.mission.list(query=query))
    _listed(w, items, w.me.mission, lambda item: str(item["drone_id"]))
    _empty(w, w.me.client.mission.list(query={"drone_id": w.other.drone}))


def _list_alerts(w: World) -> None:
    items = _pages(w, lambda query: w.me.client.alert.list(query=query))
    _listed(w, items, w.me.alert, lambda item: str(item["drone_id"]))
    _empty(w, w.me.client.alert.list(query={"drone_id": w.other.drone}))


def _list_command_log(w: World) -> None:
    """Admin only (ADR 0024): the caller's own command among the rows, no sandbox row but
    theirs, and B's drone as a filter matches nothing."""
    api = w.me.client.logs
    if not w.may(Permission.LOGS_READ):
        _forbidden(w, api.commands())
        return
    items = _pages(w, lambda query: api.commands(query=query))
    _listed(w, items, w.me.command, lambda item: str(item["drone_id"]))
    _empty(w, api.commands(query={"drone_id": w.other.drone}))


def _list_mission_event_log(w: World) -> None:
    """As the command log; the rows are events, so the caller's own is found by mission."""
    api = w.me.client.logs
    if not w.may(Permission.LOGS_READ):
        _forbidden(w, api.mission_events())
        return
    items = _pages(w, lambda query: api.mission_events(query=query))
    for item in items:
        if item["mission_id"] != w.me.mission:
            assert not is_sandbox_drone(item["drone_id"]), f"staff see event {item['id']}"
    if w.me.mission:
        assert w.me.mission in {item["mission_id"] for item in items}
    _empty(w, api.mission_events(query={"mission_id": w.other.mission}))
    _empty(w, api.mission_events(query={"drone_id": w.other.drone}))


def _remove_alert(w: World) -> None:
    """Removed or not, B's alert is 404 (alert-removal.md, "For #82")."""
    expect = _missing if w.may(Permission.ALERT_REMOVE) else _forbidden
    expect(w, w.me.client.alert.remove(w.other.alert))
    expect(w, w.me.client.alert.remove(w.other.removed_alert))


def _remove_alerts(w: World) -> None:
    """Scope first: the filter, the dry-run count, ``expected`` and the cap see the caller's
    view only. A visitor's is exactly their own alert; staff's is the fleet outside the
    sandboxes (plus their own), and B's alert stays untouched (``_unchanged``)."""
    api = w.me.client.alert
    if not w.may(Permission.ALERT_REMOVE):
        _forbidden(w, api.remove_bulk({"filter": {}, "all": True, "dry_run": True}))
        return
    preview = _seen(w, api.remove_bulk({"filter": {}, "all": True, "dry_run": True})).get_json()
    if w.me.user.role is Role.VISITOR:
        assert preview == {"matched": 1 if w.me.alert else 0, "capped": False}
    aimed = _seen(w, api.remove_bulk({"filter": {"drone_id": w.other.drone}, "dry_run": True}))
    assert aimed.get_json() == {"matched": 0, "capped": False}
    removed = _seen(w, api.remove_bulk({"filter": {}, "all": True, "expected": preview["matched"]}))
    assert removed.get_json() == {"removed": preview["matched"], "capped": preview["capped"]}


def _get_sandbox(w: World, response: TestResponse) -> None:
    """The caller's own sandbox, or 404 for one who never started one."""
    _seen(w, response)
    if w.me.namespace is None:
        assert response.status_code == 404
    else:
        assert response.get_json()["namespace"] == w.me.namespace


def _no_challenge(_w: World, response: TestResponse) -> None:
    """No human check in this walk (no Turnstile keys): 404. It holds no namespace data either
    way, only the server's public site key (issue #314)."""
    assert response.status_code == 404


def _started(w: World, response: TestResponse) -> None:
    """A new namespace of the caller's own (their earlier run ends; B's never)."""
    body = _seen(w, response).get_json()
    assert body["state"] == "STARTING"
    assert body["namespace"] not in {w.me.namespace, w.other.namespace}


def _stopped(w: World, response: TestResponse) -> None:
    _seen(w, response)
    assert response.status_code == 202
    assert response.get_json()["namespace"] != w.other.namespace


def _register_in_other(w: World, response: TestResponse) -> None:
    """The sb prefix is reserved: nobody registers a drone into a sandbox (#111)."""
    _invalid(w, response)
    assert "id" in response.get_json()["fields"]


def _other_drone(w: World) -> dict[str, Any]:
    return {"id": f"{w.other.namespace}-d002", "name": "x", "home": {"lat": 0, "lon": 0}}


P = Permission
WALK: dict[tuple[str, str], Check] = {
    # No namespaced data: called, and nothing of B may come back.
    ("POST", "/auth/login"): _login_as_other,
    ("POST", "/auth/refresh"): lambda w: _quiet(w, w.me.client.auth.refresh()),
    ("POST", "/auth/logout"): lambda w: _quiet(w, w.me.client.auth.logout()),
    ("POST", "/auth/visitor"): _start_visitor_session,
    ("GET", "/auth/me"): _me,
    ("GET", "/healthz"): lambda w: _quiet(w, w.me.client.health.liveness(versioned=True)),
    ("GET", "/readyz"): lambda w: _quiet(w, w.me.client.health.readiness(versioned=True)),
    # Admin only (403 before any lookup for everyone else). B is a visitor: 404 on /users.
    ("GET", "/users"): _gate(P.USER_ADMIN, lambda w: w.me.client.user.list(), _ok),
    ("POST", "/users"): _gate(P.USER_ADMIN, lambda w: w.me.client.user.create({}), _invalid),
    ("PATCH", "/users/{user_id}"): _gate(
        P.USER_ADMIN,
        lambda w: w.me.client.user.update(w.other.user.id, {"is_active": False}),
        _missing,
    ),
    ("GET", "/audit"): _gate(P.AUDIT_READ, lambda w: w.me.client.audit.list(), _ok),
    # Not namespaced (issue 230): any role sends, the admin reads and deletes; a row holds
    # nothing of any user, so no B marker can show.
    ("POST", "/feedback"): lambda w: _stored(w, w.me.client.feedback.send({"rating": 3})),
    ("GET", "/feedback"): _gate(P.FEEDBACK_READ, lambda w: w.me.client.feedback.list(), _ok),
    ("DELETE", "/feedback/{feedback_id}"): _gate(
        P.FEEDBACK_DELETE, lambda w: w.me.client.feedback.delete(uuid.uuid4()), _missing
    ),
    ("POST", "/drones"): _gate(
        P.DRONE_ADMIN, lambda w: w.me.client.drone.register(_other_drone(w)), _register_in_other
    ),
    ("DELETE", "/drones/{drone_id}"): _gate(
        P.DRONE_ADMIN, lambda w: w.me.client.drone.remove(w.other.drone), _missing
    ),
    # Namespaced: B's ids are 404, lists hold no B row.
    ("GET", "/drones"): _list_drones,
    ("GET", "/drones/{drone_id}"): lambda w: _missing(w, w.me.client.drone.get(w.other.drone)),
    ("GET", "/drones/{drone_id}/telemetry"): lambda w: _missing(
        w, w.me.client.drone.telemetry(w.other.drone)
    ),
    ("GET", "/drones/{drone_id}/commands"): lambda w: _missing(
        w, w.me.client.drone.commands(w.other.drone)
    ),
    ("POST", "/drones/{drone_id}/commands"): _gate(
        P.COMMAND_SEND, lambda w: w.me.client.drone.send(w.other.drone, {"type": "LAND"}), _missing
    ),
    ("POST", "/drones/{drone_id}/fly-to"): _gate(
        P.COMMAND_SEND,
        lambda w: w.me.client.drone.fly_to(
            w.other.drone, {"lat": 32.05, "lon": 34.8, "altitude_m": 20}
        ),
        _missing,
    ),
    ("GET", "/commands"): _list_command_log,
    ("GET", "/mission-events"): _list_mission_event_log,
    ("GET", "/commands/{command_id}"): lambda w: _missing(
        w, w.me.client.command.get(w.other.command)
    ),
    ("GET", "/missions"): _list_missions,
    ("POST", "/missions"): _gate(
        P.MISSION_WRITE,
        lambda w: w.me.client.mission.create({"drone_id": w.other.drone, "waypoints": WAYPOINTS}),
        _missing,
    ),
    ("GET", "/missions/{mission_id}"): lambda w: _missing(
        w, w.me.client.mission.get(w.other.mission)
    ),
    ("GET", "/missions/{mission_id}/events"): lambda w: _missing(
        w, w.me.client.mission.events(w.other.mission)
    ),
    ("PATCH", "/missions/{mission_id}"): _gate(
        P.MISSION_WRITE, lambda w: w.me.client.mission.rename(w.other.mission, "mine"), _missing
    ),
    ("DELETE", "/missions/{mission_id}"): _gate(
        P.MISSION_REMOVE, lambda w: w.me.client.mission.remove(w.other.mission), _missing
    ),
    ("POST", "/missions/{mission_id}/start"): _gate(
        P.MISSION_WRITE, lambda w: w.me.client.mission.start(w.other.mission), _missing
    ),
    ("POST", "/missions/{mission_id}/abort"): _gate(
        P.MISSION_WRITE,
        lambda w: w.me.client.mission.abort(w.other.mission, {"action": "LAND"}),
        _missing,
    ),
    ("POST", "/missions/{mission_id}/cancel"): _gate(
        P.MISSION_WRITE, lambda w: w.me.client.mission.cancel(w.other.mission), _missing
    ),
    ("GET", "/alerts"): _list_alerts,
    ("POST", "/alerts/{alert_id}/ack"): _gate(
        P.ALERT_ACK, lambda w: w.me.client.alert.acknowledge(w.other.alert), _missing
    ),
    ("DELETE", "/alerts/{alert_id}"): _remove_alert,
    ("POST", "/alerts/remove"): _remove_alerts,
    ("POST", "/sandbox/faults"): _gate(
        P.SANDBOX_USE,
        lambda w: w.me.client.sandbox.fault({"drone_id": w.other.drone, "action": "LINK_LOSS_30S"}),
        _missing,
    ),
    # Last: these change the caller's own sandbox.
    ("GET", "/sandbox"): _gate(P.SANDBOX_USE, lambda w: w.me.client.sandbox.get(), _get_sandbox),
    ("GET", "/sandbox/challenge"): _gate(
        P.SANDBOX_USE, lambda w: w.me.client.sandbox.challenge(), _no_challenge
    ),
    ("POST", "/sandbox"): _gate(
        P.SANDBOX_USE, lambda w: w.me.client.sandbox.start({"drone_count": 1}), _started
    ),
    ("DELETE", "/sandbox"): _gate(P.SANDBOX_USE, lambda w: w.me.client.sandbox.stop(), _stopped),
}


def _operations(contract: dict[str, Any]) -> set[tuple[str, str]]:
    return {
        (method.upper(), path)
        for path, item in contract["paths"].items()
        for method in item
        if method in HTTP_METHODS
    }


def _seed(session: Session, user: User, namespace: str) -> dict[str, str]:
    """One of each namespaced row, owned by ``user``. The namespace column is generated."""
    now = datetime.now(UTC)
    drone = f"{namespace}-d001"
    session.add(Drone(id=drone, name="Sandbox drone", home_lat=32.0, home_lon=34.8))
    session.flush()
    mission = Mission(
        drone_id=drone,
        state=MissionState.PLANNED,
        waypoints=WAYPOINTS,
        correlation_id=uuid.uuid4(),
        created_by=user.id,
    )
    alerts = [
        Alert(
            drone_id=drone,
            code=AlertCode.LOW_BATTERY,
            severity=AlertSeverity.WARNING,
            message="Battery low",
            source=AlertSource.DRONE,
            raised_at=now,
            deleted_at=deleted_at,
            deleted_by=user.id if deleted_at else None,
        )
        for deleted_at in (None, now)
    ]
    command = Command(
        id=uuid.uuid4(),
        drone_id=drone,
        type="LAND",
        payload={},
        correlation_id=uuid.uuid4(),
        status=CommandStatus.SENT,
        requested_by=user.id,
    )
    session.add_all([mission, *alerts, command])
    session.flush()
    session.add(MissionEvent(mission_id=mission.id, ts=now, kind="created", data={}))
    session.add(
        Telemetry(msg_id=uuid.uuid4(), drone_id=drone, type="BATTERY", ts=now, payload={"pct": 50})
    )
    session.commit()
    return {
        "drone": drone,
        "mission": str(mission.id),
        "alert": str(alerts[0].id),
        "removed_alert": str(alerts[1].id),
        "command": str(command.id),
    }


@pytest.fixture
def tenant(
    api_app: Flask,
    db_session: Session,
    sandboxes: Sandboxes,
    make_user: Callable[[Role], User],
    actor_for: Callable[[User], Actor],
) -> Callable[[Role, bool], Tenant]:
    """A visitor or staff user, with a RUNNING sandbox and one of each resource in its
    namespace, or without one. Visitor tokens are minted, staff sign in. Sandboxes are on
    (fake simulator) while it is in use."""
    secret = api_app.extensions["skyhaul.config"].jwt_secret

    def make(role: Role, with_sandbox: bool) -> Tenant:
        if role is Role.VISITOR:
            user = User(email=visitor_email(), password_hash=None, role=Role.VISITOR)
            db_session.add(user)
            db_session.commit()
            with api_app.app_context():
                client = SkyhaulClient(api_app, token=issue_for(access_claims(user), secret))
        else:
            user = make_user(role)
            client = actor_for(user).client
        if not with_sandbox:
            return Tenant(user, client)
        namespace = geo.new_namespace()
        db_session.add(
            Sandbox(
                user_id=user.id,
                namespace=namespace,
                state=SandboxState.RUNNING,
                drone_count=1,
                options={"positions": [], "patrols": False},
            )
        )
        db_session.commit()
        return Tenant(user, client, namespace, **_seed(db_session, user, namespace))

    return make


def _unchanged(
    session: Session,
    other: Tenant,
    resets: list[str],
    spawns: list[tuple[str, dict[str, float]]],
    faults: list[tuple[str, dict[str, object]]],
) -> None:
    """B's rows are as seeded: nothing deleted, moved, acked, removed or added."""
    session.expire_all()
    prefix = f"{other.namespace}-%"
    assert session.get_one(Drone, other.drone).deleted_at is None
    assert session.get_one(Mission, uuid.UUID(other.mission)).state is MissionState.PLANNED
    alert = session.get_one(Alert, uuid.UUID(other.alert))
    assert (alert.acknowledged_at, alert.deleted_at) == (None, None)
    counts = [
        select(func.count()).select_from(Drone).where(Drone.id.like(prefix)),
        select(func.count()).select_from(Mission).where(Mission.drone_id.like(prefix)),
        select(func.count()).select_from(Command).where(Command.drone_id.like(prefix)),
    ]
    assert [session.scalar(count) for count in counts] == [1, 1, 1]
    sandbox = session.scalars(select(Sandbox).where(Sandbox.namespace == other.namespace)).one()
    assert (sandbox.state, sandbox.error) == (SandboxState.RUNNING, None)
    # The simulator never got a call for B's namespace either.
    assert other.namespace not in resets
    assert other.namespace not in {namespace for namespace, _ in spawns}
    assert other.drone not in {drone for drone, _ in faults}


def _walk_every_operation(world: World) -> None:
    """Run every isolation check, naming the contract operation whose check failed."""
    for operation, check in WALK.items():
        try:
            check(world)
        except AssertionError as failure:
            raise AssertionError(f"{operation}: {failure}") from failure


CALLERS = [
    (Role.VISITOR, True),
    (Role.VISITOR, False),
    (Role.ADMIN, True),
    (Role.ADMIN, False),
    (Role.DISPATCHER, False),
    (Role.VIEWER, False),
]


@pytest.mark.parametrize(
    ("role", "with_sandbox"),
    CALLERS,
    ids=[f"{role.value}{'' if own else '-without-sandbox'}" for role, own in CALLERS],
)
def test_nobody_sees_or_changes_another_users_sandbox_on_any_contract_path(
    contract: dict[str, Any],
    tenant: Callable[[Role, bool], Tenant],
    db_session: Session,
    sandboxes: Sandboxes,
    role: Role,
    with_sandbox: bool,
) -> None:
    operations = _operations(contract)
    assert not operations - set(WALK), "contract paths without an isolation entry"
    assert not set(WALK) - operations, "isolation entries for paths not in the contract"

    other = tenant(Role.VISITOR, True)
    world = World(me=tenant(role, with_sandbox), other=other)
    _walk_every_operation(world)
    sandboxes.settle()

    _unchanged(
        db_session,
        other,
        sandboxes.control.resets,
        sandboxes.control.spawns,
        sandboxes.control.faults,
    )
    # The 404s are scoping, not missing rows: B still sees B's drone.
    assert other.client.drone.get(other.drone).status_code == 200
    if world.me.namespace:
        # The caller's New simulation ended their run and deleted their rows, and only theirs.
        assert world.me.namespace in sandboxes.control.resets
        db_session.expire_all()
        assert db_session.get(Drone, world.me.drone) is None
