"""The namespace isolation walk (ADR 0019, #82).

Two visitors, A and B, each own a namespace with a drone, a mission (with an event), a live
alert, a removed alert, a command and a telemetry row. Every operation of the OpenAPI
contract has an entry in ``WALK`` that calls it as the caller against B's ids: 404 (or 403
where the visitor role lacks the permission), lists without B's rows, bulk removal that
neither counts nor touches B's alerts, and no response that mentions B at all. A contract
operation without an entry, or an entry without an operation, fails the walk.

The walk runs twice: as A (who must still see their own rows) and as a visitor without a
sandbox (who must see nothing). Sandboxes are on for the walk, with a fake simulator, so
``POST /auth/visitor`` and the ``/sandbox`` paths run for real. A and B are rows made here: a
RUNNING ``sandboxes`` row each (``visitor_namespace`` reads it) and tokens minted directly.
The ``/sandbox`` entries come last: a New simulation ends A's run and deletes A's rows, and
must never touch B's.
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
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from werkzeug.test import TestResponse

from .conftest import Sandboxes

pytestmark = pytest.mark.integration

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}
WAYPOINTS = [{"lat": 32.0, "lon": 34.8, "altitude_m": 30.0}]


@dataclass(frozen=True)
class Tenant:
    """A visitor and, if they have a namespace, one of each namespaced resource."""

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
        """Strings that must never appear in another visitor's responses."""
        return self.ids() | ({self.namespace} if self.namespace else set())


@dataclass(frozen=True)
class World:
    me: Tenant  # the caller
    other: Tenant  # B: never seen, never changed


Check = Callable[[World], None]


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


def _listed(w: World, response: TestResponse, own: str) -> None:
    """Only the caller's rows, and their own one among them."""
    _seen(w, response)
    assert response.status_code == 200
    ids = {item["id"] for item in response.get_json()["items"]}
    assert ids <= w.me.ids()
    if own:
        assert own in ids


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


def _list_missions(w: World) -> None:
    _listed(w, w.me.client.mission.list(), w.me.mission)
    _empty(w, w.me.client.mission.list(query={"drone_id": w.other.drone}))


def _list_alerts(w: World) -> None:
    _listed(w, w.me.client.alert.list(), w.me.alert)
    _empty(w, w.me.client.alert.list(query={"drone_id": w.other.drone}))


def _remove_alert(w: World) -> None:
    """Removed or not, B's alert is 404 (alert-removal.md, "For #82")."""
    _missing(w, w.me.client.alert.remove(w.other.alert))
    _missing(w, w.me.client.alert.remove(w.other.removed_alert))


def _remove_alerts(w: World) -> None:
    """Scope first: the filter, the dry-run count, ``expected`` and the cap see A's only."""
    api, own = w.me.client.alert, 1 if w.me.alert else 0
    preview = _seen(w, api.remove_bulk({"filter": {}, "all": True, "dry_run": True}))
    assert preview.get_json() == {"matched": own, "capped": False}
    aimed = _seen(w, api.remove_bulk({"filter": {"drone_id": w.other.drone}, "dry_run": True}))
    assert aimed.get_json() == {"matched": 0, "capped": False}
    removed = _seen(w, api.remove_bulk({"filter": {}, "all": True, "expected": own}))
    assert removed.get_json() == {"removed": own, "capped": False}


def _get_sandbox(w: World) -> None:
    """The caller's own sandbox, or 404 for a visitor who never started one."""
    response = _seen(w, w.me.client.sandbox.get())
    if w.me.namespace is None:
        assert response.status_code == 404
    else:
        assert response.get_json()["namespace"] == w.me.namespace


def _start_sandbox(w: World) -> None:
    """A new namespace of the caller's own (A's earlier run ends; B's never)."""
    body = _seen(w, w.me.client.sandbox.start({"drone_count": 1})).get_json()
    assert body["state"] == "STARTING"
    assert body["namespace"] not in {w.me.namespace, w.other.namespace}


def _stop_sandbox(w: World) -> None:
    response = _seen(w, w.me.client.sandbox.stop())
    assert response.status_code == 202
    assert response.get_json()["namespace"] != w.other.namespace


def _register_in_other(w: World) -> None:
    body = {"id": f"{w.other.namespace}-d002", "name": "x", "home": {"lat": 0, "lon": 0}}
    _forbidden(w, w.me.client.drone.register(body))


WALK: dict[tuple[str, str], Check] = {
    # No namespaced data: called, and nothing of B may come back.
    ("POST", "/auth/login"): _login_as_other,
    ("POST", "/auth/refresh"): lambda w: _quiet(w, w.me.client.auth.refresh()),
    ("POST", "/auth/logout"): lambda w: _quiet(w, w.me.client.auth.logout()),
    ("POST", "/auth/visitor"): _start_visitor_session,
    ("GET", "/auth/me"): _me,
    ("GET", "/healthz"): lambda w: _quiet(w, w.me.client.health.liveness(versioned=True)),
    ("GET", "/readyz"): lambda w: _quiet(w, w.me.client.health.readiness(versioned=True)),
    # Staff only: the visitor role lacks the permission (403 before any lookup).
    ("GET", "/users"): lambda w: _forbidden(w, w.me.client.user.list()),
    ("POST", "/users"): lambda w: _forbidden(w, w.me.client.user.create({})),
    ("PATCH", "/users/{user_id}"): lambda w: _forbidden(
        w, w.me.client.user.update(w.other.user.id, {"is_active": False})
    ),
    ("GET", "/audit"): lambda w: _forbidden(w, w.me.client.audit.list()),
    ("POST", "/drones"): _register_in_other,
    ("DELETE", "/drones/{drone_id}"): lambda w: _forbidden(
        w, w.me.client.drone.remove(w.other.drone)
    ),
    # Namespaced: B's ids are 404, lists hold the caller's rows only.
    ("GET", "/drones"): lambda w: _listed(w, w.me.client.fleet.get_fleet(), w.me.drone),
    ("GET", "/drones/{drone_id}"): lambda w: _missing(w, w.me.client.drone.get(w.other.drone)),
    ("GET", "/drones/{drone_id}/telemetry"): lambda w: _missing(
        w, w.me.client.drone.telemetry(w.other.drone)
    ),
    ("GET", "/drones/{drone_id}/commands"): lambda w: _missing(
        w, w.me.client.drone.commands(w.other.drone)
    ),
    ("POST", "/drones/{drone_id}/commands"): lambda w: _missing(
        w, w.me.client.drone.send(w.other.drone, {"type": "LAND"})
    ),
    ("GET", "/commands/{command_id}"): lambda w: _missing(
        w, w.me.client.command.get(w.other.command)
    ),
    ("GET", "/missions"): _list_missions,
    ("POST", "/missions"): lambda w: _missing(
        w, w.me.client.mission.create({"drone_id": w.other.drone, "waypoints": WAYPOINTS})
    ),
    ("GET", "/missions/{mission_id}"): lambda w: _missing(
        w, w.me.client.mission.get(w.other.mission)
    ),
    ("GET", "/missions/{mission_id}/events"): lambda w: _missing(
        w, w.me.client.mission.events(w.other.mission)
    ),
    ("POST", "/missions/{mission_id}/start"): lambda w: _missing(
        w, w.me.client.mission.start(w.other.mission)
    ),
    ("POST", "/missions/{mission_id}/abort"): lambda w: _missing(
        w, w.me.client.mission.abort(w.other.mission, {"action": "LAND"})
    ),
    ("POST", "/missions/{mission_id}/cancel"): lambda w: _missing(
        w, w.me.client.mission.cancel(w.other.mission)
    ),
    ("GET", "/alerts"): _list_alerts,
    ("POST", "/alerts/{alert_id}/ack"): lambda w: _missing(
        w, w.me.client.alert.acknowledge(w.other.alert)
    ),
    ("DELETE", "/alerts/{alert_id}"): _remove_alert,
    ("POST", "/alerts/remove"): _remove_alerts,
    ("POST", "/sandbox/faults"): lambda w: _missing(
        w, w.me.client.sandbox.fault({"drone_id": w.other.drone, "action": "LINK_LOSS_30S"})
    ),
    # Last: these change the caller's own sandbox.
    ("GET", "/sandbox"): _get_sandbox,
    ("POST", "/sandbox"): _start_sandbox,
    ("DELETE", "/sandbox"): _stop_sandbox,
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
def visitor(api_app: Flask, db_session: Session, sandboxes: Sandboxes) -> Callable[[bool], Tenant]:
    """A visitor with a RUNNING sandbox and one of each resource in its namespace, or with
    no sandbox. Sandboxes are on (fake simulator) while it is in use."""
    secret = api_app.extensions["skyhaul.config"].jwt_secret

    def make(with_sandbox: bool) -> Tenant:
        user = User(email=visitor_email(), password_hash=None, role=Role.VISITOR)
        db_session.add(user)
        db_session.commit()
        with api_app.app_context():
            client = SkyhaulClient(api_app, token=issue_for(access_claims(user), secret))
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


@pytest.mark.parametrize("with_sandbox", [True, False], ids=["visitor", "visitor-without-sandbox"])
def test_a_visitor_never_sees_or_changes_another_namespace_on_any_contract_path(
    contract: dict[str, Any],
    visitor: Callable[[bool], Tenant],
    admin: Actor,
    db_session: Session,
    sandboxes: Sandboxes,
    with_sandbox: bool,
) -> None:
    operations = _operations(contract)
    assert not operations - set(WALK), "contract paths without an isolation entry"
    assert not set(WALK) - operations, "isolation entries for paths not in the contract"

    other = visitor(True)
    world = World(me=visitor(with_sandbox), other=other)
    for operation, check in WALK.items():
        try:
            check(world)
        except AssertionError as failure:
            raise AssertionError(f"{operation}: {failure}") from failure
    sandboxes.settle()

    _unchanged(
        db_session,
        other,
        sandboxes.control.resets,
        sandboxes.control.spawns,
        sandboxes.control.faults,
    )
    # The 404s are scoping, not missing rows: B and staff still see B's drone.
    assert other.client.drone.get(other.drone).status_code == 200
    assert admin.client.drone.get(other.drone).status_code == 200
    if world.me.namespace:
        # A's New simulation ended A's run and deleted A's rows, and only A's.
        assert world.me.namespace in sandboxes.control.resets
        assert admin.client.drone.get(world.me.drone).status_code == 404
