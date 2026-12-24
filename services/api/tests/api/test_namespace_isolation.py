"""The namespace isolation walk, over HTTP (ADR 0019, #82, #111).

B is a visitor who owns a RUNNING sandbox with one of each row (``add_sandbox_rows``): a
drone, a mission with an event, a live alert, a removed alert, a command and a telemetry row.
Every operation of the OpenAPI contract has an entry in ``WALK`` that calls it as the caller
against B's ids: 404, or 403 where the contract says the caller's role lacks the operation's
permission; lists without B's rows; a bulk removal that neither counts nor touches B's alerts;
and no answer that mentions B's ids or namespace (every probe watches for them). A contract
operation without an entry, or an entry without an operation, fails the walk.

The walk runs once per caller: a visitor A with a sandbox of their own (who must still see
their own rows), a visitor without a sandbox (who must see nothing), an admin with a sandbox of
their own and one without, a dispatcher and a viewer. Staff see the fleet outside the sandboxes
and, for an admin, their own sandbox, but never B's (#111). The expected permissions are read
from the contract (``x-permission``, ``x-role-permissions``), never from the product's tables.
Sandboxes are on, with the fake simulator, so ``POST /auth/visitor`` and the sandbox routes run
for real. The sandbox entries come last: a New simulation ends the caller's run and deletes
their rows, and must never touch B's.
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, Protocol

import pytest
from api_environment.seed import SandboxRows
from api_environment.skyhaul import Skyhaul, SkyhaulWithSandboxes
from skyhaul_fleet_core.models import (
    Alert,
    Command,
    Drone,
    Mission,
    MissionState,
    Role,
    Sandbox,
    SandboxState,
)
from sqlalchemy import func, select

from tests.client import routes
from tests.client.actor import Actor
from tests.client.client import SkyhaulApi, VisitorSession
from tests.client.route import Route
from tests.client.transport import ProbeAnswer

pytestmark = pytest.mark.integration

ANY_USER = "any"
SANDBOX_PREFIX = "sb"
"""Every namespace that starts with it is a sandbox's (ADR 0019)."""
WAYPOINTS = [{"lat": 32.0, "lon": 34.8, "altitude_m": 30.0}]
PAGE = 200

Expected = tuple[int, str | None]
"""A status and the error code (``None``: any code)."""
FORBIDDEN: Expected = (HTTPStatus.FORBIDDEN, "forbidden")
MISSING: Expected = (HTTPStatus.NOT_FOUND, "not_found")
INVALID: Expected = (HTTPStatus.UNPROCESSABLE_ENTITY, "validation_failed")
OK: Expected = (HTTPStatus.OK, "")
STORED: Expected = (HTTPStatus.CREATED, "")


@dataclass(frozen=True)
class Tenant:
    """The caller: a signed-in user and, if they own a sandbox, its rows."""

    role: Role
    who: Actor | VisitorSession
    rows: SandboxRows | None = None

    @property
    def api(self) -> SkyhaulApi:
        return self.who.api

    @property
    def user_id(self) -> str:
        return self.who.user.id

    def ids(self) -> set[str]:
        return self.rows.ids() if self.rows else set()

    def own(self, pick: Callable[[SandboxRows], str]) -> str | None:
        return pick(self.rows) if self.rows else None


@dataclass(frozen=True)
class World:
    me: Tenant
    b: SandboxRows
    """B's rows: never seen, never changed."""
    b_visit: VisitorSession
    permissions: Mapping[str, str | None]
    """The contract's ``x-permission`` by operation id (``None``: no session needed)."""
    held: frozenset[str]
    """The contract's ``x-role-permissions`` of the caller's role."""

    def may(self, route: Route) -> bool:
        permission = self.permissions[route.operation_id]
        return permission in (None, ANY_USER) or permission in self.held

    def watched(self) -> frozenset[str]:
        """What must never appear in an answer to the caller."""
        return frozenset(self.b.ids() | {self.b.namespace})


Check = Callable[[World], None]


class Page(Protocol):
    @property
    def items(self) -> Sequence[Any]: ...

    @property
    def next_cursor(self) -> str | None: ...


def probe(
    w: World,
    route: Route,
    body: Mapping[str, object] | None = None,
    query: Mapping[str, str | int] | None = None,
    **params: str,
) -> ProbeAnswer:
    """One call as the caller, whatever its status: never a 5xx, never a word of B anywhere
    in the raw body."""
    answer = w.me.api.call(route, body=body, watch=w.watched(), query=query, **params)
    assert not answer.mentioned, f"{route.operation_id} mentions B: {sorted(answer.mentioned)}"
    assert answer.status < HTTPStatus.INTERNAL_SERVER_ERROR, (
        f"{route.operation_id} failed: {answer.status}"
    )
    return answer


def answers(
    w: World,
    route: Route,
    held: Expected,
    body: Mapping[str, object] | None = None,
    query: Mapping[str, str | int] | None = None,
    **params: str,
) -> ProbeAnswer:
    """``held`` when the caller's role holds the operation's permission, else 403."""
    got = probe(w, route, body, query, **params)
    status, error = held if w.may(route) else FORBIDDEN
    assert got.status == status, f"{route.operation_id}: {got.status} {got.error}"
    if error is not None:
        assert got.error == error, f"{route.operation_id}: {got.status} {got.error}"
    return got


def every(w: World, route: Route, fetch: Callable[[str | None], Page]) -> list[Any]:
    """Every item of a list, page by page (staff lists hold the whole fleet). Each page is
    also asked as a probe, so its raw body is searched for B, fields the client's model does
    not declare included."""
    items: list[Any] = []
    cursor: str | None = None
    while True:
        query: dict[str, str | int] = {"limit": PAGE} | ({"cursor": cursor} if cursor else {})
        answers(w, route, OK, query=query)
        page = fetch(cursor)
        items += page.items
        if page.next_cursor is None:
            return items
        cursor = page.next_cursor


def filtered_to_b(w: World, route: Route, fetch: Callable[[], Page], **query: str) -> None:
    """The list filtered by B's id matches nothing, and its raw body says nothing of B."""
    answers(w, route, OK, query=query)
    assert fetch().items == (), f"{route.operation_id} filtered by B lists B's rows"


def in_a_sandbox(drone_id: str) -> bool:
    return drone_id.split("-", 1)[0].startswith(SANDBOX_PREFIX)


def listed(
    w: World,
    route: Route,
    items: list[Any],
    own: str | None,
    drone_of: Callable[[Any], str],
) -> None:
    """The caller's own rows, their own one among them; staff also the fleet outside the
    sandboxes, but no row of any sandbox not their own."""
    for item in items:
        if item.id in w.me.ids():
            continue
        assert w.me.role != Role.VISITOR, f"{route.operation_id}: a visitor sees {item.id}"
        assert not in_a_sandbox(drone_of(item)), f"{route.operation_id}: staff see {item.id}"
    if own is not None:
        assert own in {item.id for item in items}, f"{route.operation_id}: own row missing"


def login_as_b(w: World) -> None:
    probe(w, routes.LOGIN, {"email": w.b_visit.user.email, "password": secrets.token_urlsafe(12)})


def start_visitor_session(w: World) -> None:
    """A new visitor of their own: neither the caller nor B, and nothing of B in the answer."""
    answers(w, routes.START_VISITOR_SESSION, STORED, {})
    started = w.me.api.auth.start_visitor().data.user
    assert started.role == Role.VISITOR
    assert started.id not in {w.me.user_id, w.b_visit.user.id}


def get_me(w: World) -> None:
    answers(w, routes.GET_ME, OK)
    assert w.me.api.users.me().data.id == w.me.user_id


def register_into_b(w: World) -> None:
    """The sb prefix is reserved: nobody registers a drone into a sandbox (#111)."""
    body = {"id": f"{w.b.namespace}-d002", "name": "x", "home": {"lat": 0, "lon": 0}}
    got = answers(w, routes.CREATE_DRONE, INVALID, body)
    if w.may(routes.CREATE_DRONE):
        assert "id" in got.fields


def list_drones(w: World) -> None:
    route = routes.LIST_DRONES
    drones = every(w, route, lambda cursor: w.me.api.drones.list(limit=PAGE, cursor=cursor).data)
    listed(w, route, drones, w.me.own(lambda rows: rows.drone), lambda drone: drone.id)


def list_missions(w: World) -> None:
    route = routes.LIST_MISSIONS
    missions = every(
        w,
        route,
        lambda cursor: w.me.api.missions.list(drone_id=None, limit=PAGE, cursor=cursor).data,
    )
    listed(w, route, missions, w.me.own(lambda rows: rows.mission), lambda m: m.drone_id)
    filtered_to_b(
        w, route, lambda: w.me.api.missions.list(drone_id=w.b.drone).data, drone_id=w.b.drone
    )


def list_alerts(w: World) -> None:
    route = routes.LIST_ALERTS
    alerts = every(
        w, route, lambda cursor: w.me.api.alerts.list(drone_id=None, limit=PAGE, cursor=cursor).data
    )
    listed(w, route, alerts, w.me.own(lambda rows: rows.alert), lambda alert: alert.drone_id)
    filtered_to_b(
        w, route, lambda: w.me.api.alerts.list(drone_id=w.b.drone).data, drone_id=w.b.drone
    )


def list_command_log(w: World) -> None:
    """Admin only (ADR 0024): the caller's own command among the rows, no sandbox row but
    theirs, and B's drone as a filter matches nothing."""
    route = routes.LIST_COMMAND_LOG
    if not w.may(route):
        answers(w, route, FORBIDDEN)
        return
    logs = w.me.api.logs
    rows = every(w, route, lambda cursor: logs.commands(limit=PAGE, cursor=cursor).data)
    listed(w, route, rows, w.me.own(lambda own: own.command), lambda row: row.drone_id)
    filtered_to_b(w, route, lambda: logs.commands(drone_id=w.b.drone).data, drone_id=w.b.drone)


def list_mission_event_log(w: World) -> None:
    """As the command log; the rows are events, so the caller's own is found by mission."""
    route = routes.LIST_MISSION_EVENT_LOG
    if not w.may(route):
        answers(w, route, FORBIDDEN)
        return
    logs = w.me.api.logs
    events = every(w, route, lambda cursor: logs.mission_events(limit=PAGE, cursor=cursor).data)
    mine = w.me.own(lambda rows: rows.mission)
    for event in events:
        if event.mission_id != mine:
            assert not in_a_sandbox(event.drone_id), f"staff see event {event.id}"
    if mine is not None:
        assert mine in {event.mission_id for event in events}
    filtered_to_b(
        w, route, lambda: logs.mission_events(mission_id=w.b.mission).data, mission_id=w.b.mission
    )
    filtered_to_b(
        w, route, lambda: logs.mission_events(drone_id=w.b.drone).data, drone_id=w.b.drone
    )


def remove_b_alerts(w: World) -> None:
    """Removed or not, B's alert is 404 (alert-removal.md, "For #82")."""
    answers(w, routes.REMOVE_ALERT, MISSING, alert_id=w.b.alert)
    answers(w, routes.REMOVE_ALERT, MISSING, alert_id=w.b.removed_alert)


def remove_alerts(w: World) -> None:
    """Scope first: the filter, the dry-run count, ``expected`` and the cap see the caller's
    view only. A visitor's is exactly their own alert; staff's is the fleet outside the
    sandboxes (plus their own), and B's alert stays untouched (``unchanged``)."""
    route = routes.REMOVE_ALERTS
    answers(w, route, OK, {"filter": {}, "all": True, "dry_run": True})
    if not w.may(route):
        return
    alerts = w.me.api.alerts
    preview = alerts.count_matching(everything=True).data
    if w.me.role == Role.VISITOR:
        assert (preview.matched, preview.capped) == (1 if w.me.rows else 0, False)
    aimed = alerts.count_matching(drone_id=w.b.drone).data
    assert (aimed.matched, aimed.capped) == (0, False)
    removed = alerts.remove_matching(everything=True, expected=preview.matched).data
    assert (removed.removed, removed.capped) == (preview.matched, preview.capped)


def get_sandbox(w: World) -> None:
    """The caller's own sandbox, or 404 for one who never started one."""
    route = routes.GET_SANDBOX
    answers(w, route, OK if w.me.rows else MISSING)
    if w.may(route) and w.me.rows:
        current = w.me.api.sandbox.current().data
        assert current.namespace == w.me.rows.namespace


def start_sandbox(w: World) -> None:
    """A new namespace of the caller's own (their earlier run ends; B's never)."""
    route = routes.START_SANDBOX
    answers(w, route, (HTTPStatus.ACCEPTED, ""), {"drone_count": 1})
    if not w.may(route):
        return
    started = w.me.api.sandbox.current().data
    # The run goes on by itself, so by this read it may have started already.
    assert started.state in ("STARTING", "RUNNING")
    assert started.namespace not in {w.me.own(lambda rows: rows.namespace), w.b.namespace}


def stop_sandbox(w: World) -> None:
    route = routes.STOP_SANDBOX
    answers(w, route, (HTTPStatus.ACCEPTED, ""))
    if not w.may(route):
        return
    stopped = w.me.api.sandbox.current().data
    assert stopped.namespace != w.b.namespace


Body = Mapping[str, object]


def entry(
    route: Route,
    held: Expected,
    body: Body | Callable[[World], Body] | None = None,
    **ids: Callable[[World], str],
) -> Check:
    """A check that calls ``route`` with B's ids (``drone_id=lambda w: w.b.drone``, a body
    made the same way) and expects ``held``, or 403 without the permission."""

    def check(w: World) -> None:
        sent = body(w) if callable(body) else body
        answers(w, route, held, sent, **{name: pick(w) for name, pick in ids.items()})

    return check


def quiet(route: Route) -> Check:
    """A path without namespaced data: whatever it answers, nothing of B. Readiness may be 503
    while the publisher reconnects, which says nothing about isolation."""

    def check(w: World) -> None:
        answer = w.me.api.call(route, watch=w.watched())
        assert not answer.mentioned, f"{route.operation_id} mentions B: {sorted(answer.mentioned)}"

    return check


R = routes
B_DRONE: Callable[[World], str] = lambda w: w.b.drone  # noqa: E731
B_MISSION: Callable[[World], str] = lambda w: w.b.mission  # noqa: E731
FLY_TO_POINT = {"lat": 32.05, "lon": 34.8, "altitude_m": 20}
WALK: dict[Route, Check] = {
    # No namespaced data: called, and nothing of B may come back.
    R.LOGIN: login_as_b,
    R.REFRESH_SESSION: quiet(R.REFRESH_SESSION),
    R.LOGOUT: quiet(R.LOGOUT),
    R.START_VISITOR_SESSION: start_visitor_session,
    R.GET_ME: get_me,
    R.HEALTHZ: quiet(R.HEALTHZ),
    R.READYZ: quiet(R.READYZ),
    # Admin only (403 before any lookup for everyone else). B is a visitor: 404 on /users.
    R.LIST_USERS: entry(R.LIST_USERS, OK),
    R.CREATE_USER: entry(R.CREATE_USER, INVALID, {}),
    R.UPDATE_USER: entry(
        R.UPDATE_USER, MISSING, {"is_active": False}, user_id=lambda w: w.b_visit.user.id
    ),
    R.LIST_AUDIT: entry(R.LIST_AUDIT, OK),
    # Not namespaced (issue 230): any role sends, the admin reads and deletes; a row holds
    # nothing of any user, so no B marker can show.
    R.SEND_FEEDBACK: entry(R.SEND_FEEDBACK, STORED, {"rating": 3}),
    R.LIST_FEEDBACK: entry(R.LIST_FEEDBACK, OK),
    R.DELETE_FEEDBACK: entry(R.DELETE_FEEDBACK, MISSING, feedback_id=lambda _: str(uuid.uuid4())),
    R.CREATE_DRONE: register_into_b,
    R.DELETE_DRONE: entry(R.DELETE_DRONE, MISSING, drone_id=B_DRONE),
    # Namespaced: B's ids are 404, lists hold no B row.
    R.LIST_DRONES: list_drones,
    R.GET_DRONE: entry(R.GET_DRONE, MISSING, drone_id=B_DRONE),
    R.LIST_TELEMETRY: entry(R.LIST_TELEMETRY, MISSING, drone_id=B_DRONE),
    R.LIST_DRONE_COMMANDS: entry(R.LIST_DRONE_COMMANDS, MISSING, drone_id=B_DRONE),
    R.SEND_COMMAND: entry(R.SEND_COMMAND, MISSING, {"type": "LAND"}, drone_id=B_DRONE),
    R.FLY_TO: entry(R.FLY_TO, MISSING, FLY_TO_POINT, drone_id=B_DRONE),
    R.LIST_COMMAND_LOG: list_command_log,
    R.LIST_MISSION_EVENT_LOG: list_mission_event_log,
    R.GET_COMMAND: entry(R.GET_COMMAND, MISSING, command_id=lambda w: w.b.command),
    R.LIST_MISSIONS: list_missions,
    R.CREATE_MISSION: entry(
        R.CREATE_MISSION, MISSING, lambda w: {"drone_id": w.b.drone, "waypoints": WAYPOINTS}
    ),
    R.GET_MISSION: entry(R.GET_MISSION, MISSING, mission_id=B_MISSION),
    R.LIST_MISSION_EVENTS: entry(R.LIST_MISSION_EVENTS, MISSING, mission_id=B_MISSION),
    R.UPDATE_MISSION: entry(R.UPDATE_MISSION, MISSING, {"name": "mine"}, mission_id=B_MISSION),
    R.REMOVE_MISSION: entry(R.REMOVE_MISSION, MISSING, mission_id=B_MISSION),
    R.START_MISSION: entry(R.START_MISSION, MISSING, mission_id=B_MISSION),
    R.ABORT_MISSION: entry(R.ABORT_MISSION, MISSING, {"action": "LAND"}, mission_id=B_MISSION),
    R.CANCEL_MISSION: entry(R.CANCEL_MISSION, MISSING, mission_id=B_MISSION),
    R.LIST_ALERTS: list_alerts,
    R.ACK_ALERT: entry(R.ACK_ALERT, MISSING, alert_id=lambda w: w.b.alert),
    R.REMOVE_ALERT: remove_b_alerts,
    R.REMOVE_ALERTS: remove_alerts,
    R.INJECT_SANDBOX_FAULT: entry(
        R.INJECT_SANDBOX_FAULT,
        MISSING,
        lambda w: {"drone_id": w.b.drone, "action": "LINK_LOSS_30S"},
    ),
    # Last: these change the caller's own sandbox.
    R.GET_SANDBOX: get_sandbox,
    R.GET_SANDBOX_CHALLENGE: entry(R.GET_SANDBOX_CHALLENGE, (HTTPStatus.NOT_FOUND, None)),
    R.START_SANDBOX: start_sandbox,
    R.STOP_SANDBOX: stop_sandbox,
}
"""Without Turnstile keys the challenge is 404; it holds no namespace data either way, only
the server's public site key (issue #314)."""


def contract_permissions(contract: dict[str, Any]) -> dict[str, str | None]:
    return {
        operation["operationId"]: operation.get("x-permission")
        for item in contract["paths"].values()
        for operation in item.values()
        if isinstance(operation, dict)
    }


def caller(sky: Skyhaul, role: Role, with_sandbox: bool) -> Tenant:
    """Staff sign in; a visitor starts through ``POST /auth/visitor``."""
    who = sky.new_visitor() if role is Role.VISITOR else sky.new_actor(role)
    rows = sky.seed.add_sandbox_rows(who.user.id) if with_sandbox else None
    return Tenant(role, who, rows)


def unchanged(sky: SkyhaulWithSandboxes, b: SandboxRows) -> None:
    """B's rows are as written: nothing deleted, moved, acked, removed or added, and the
    simulator never got a call for B's namespace."""
    prefix = f"{b.namespace}-%"
    with sky.db.session() as db:
        assert db.get_one(Drone, b.drone).deleted_at is None
        assert db.get_one(Mission, uuid.UUID(b.mission)).state is MissionState.PLANNED
        alert = db.get_one(Alert, uuid.UUID(b.alert))
        assert (alert.acknowledged_at, alert.deleted_at) == (None, None)
        counts = [
            select(func.count()).select_from(Drone).where(Drone.id.like(prefix)),
            select(func.count()).select_from(Mission).where(Mission.drone_id.like(prefix)),
            select(func.count()).select_from(Command).where(Command.drone_id.like(prefix)),
        ]
        assert [db.scalar(count) for count in counts] == [1, 1, 1]
        sandbox = db.scalars(select(Sandbox).where(Sandbox.namespace == b.namespace)).one()
        assert (sandbox.state, sandbox.error) == (SandboxState.RUNNING, None)
    simulator = sky.sandboxes.simulator
    assert b.namespace not in simulator.resets
    assert b.namespace not in {namespace for namespace, _ in simulator.spawns}
    assert b.drone not in {drone for drone, _ in simulator.faults}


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
    skyhaul_with_sandboxes: SkyhaulWithSandboxes,
    contract: dict[str, Any],
    role: Role,
    with_sandbox: bool,
) -> None:
    sky = skyhaul_with_sandboxes
    permissions = contract_permissions(contract)
    walked = {route.operation_id for route in WALK}
    assert not set(permissions) - walked, "contract operations without an isolation entry"
    assert not walked - set(permissions), "isolation entries for operations not in the contract"
    sky.sandboxes.end_live()
    b_visit = sky.new_visitor()
    b = sky.seed.add_sandbox_rows(b_visit.user.id)
    me = caller(sky, role, with_sandbox)
    held = frozenset(contract["x-role-permissions"][role.value])
    world = World(me, b, b_visit, permissions, held)

    for check in WALK.values():
        check(world)
    sky.sandboxes.settle()

    unchanged(sky, b)
    # The 404s are scoping, not missing rows: B still sees B's drone.
    assert b_visit.api.drones.get(b.drone).data.id == b.drone
    if me.rows:
        # The caller's New simulation ended their run and deleted their rows, and only theirs.
        assert me.rows.namespace in sky.sandboxes.simulator.resets
        with sky.db.session() as db:
            assert db.get(Drone, me.rows.drone) is None
