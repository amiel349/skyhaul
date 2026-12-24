"""The Logs reads over HTTP (ADR 0024): ``GET /commands`` and ``GET /mission-events``. Admin
only, newest first with keyset paging, every filter, the entries as the contract says, events
of removed missions hidden and nothing of another user's sandbox. Moved from the integration
folder in phase 4 of docs/architecture/test-architecture.md.

The rows are written as the database owner in a fresh namespace per test (no request makes a
log row with a chosen time), and every list is narrowed to it, because the database is shared
by the whole session, except where a test proves the narrowing itself."""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import Any, Literal

import pytest
from api_environment.skyhaul import Skyhaul, SkyhaulWithSandboxes
from skyhaul_fleet_core.models import (
    Command,
    CommandStatus,
    Mission,
    MissionEvent,
    MissionState,
    Role,
    Sandbox,
    SandboxState,
)
from sqlalchemy import update

from tests.client.client import SkyhaulApi
from tests.client.domains.logs import Query
from tests.client.models import CommandLogPage, MissionEventLogPage
from tests.client.response import ApiResponse

pytestmark = pytest.mark.integration

T0 = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
WAYPOINTS = [{"lat": 32.0, "lon": 34.8, "altitude_m": 30.0}]
Which = Literal["commands", "mission_events"]
LISTS: tuple[Which, ...] = ("commands", "mission_events")


def at(seconds: int) -> datetime:
    return T0 + timedelta(seconds=seconds)


@dataclass(frozen=True)
class Seeded:
    """One drone in a fresh namespace, and who its rows are written as."""

    drone: str
    namespace: str
    owner: uuid.UUID


class Rows:
    """Log rows written straight to the database, for one test."""

    def __init__(self, skyhaul: Skyhaul, owner: str) -> None:
        self._skyhaul = skyhaul
        self._owner = uuid.UUID(owner)

    def drone(self, namespace: str | None = None) -> Seeded:
        """A drone in a fresh namespace, or in ``namespace``."""
        namespace = namespace or f"lg{secrets.token_hex(4)}"
        drone = f"{namespace}-d001"
        self._skyhaul.seed.add_drone(drone)
        return Seeded(drone, namespace, self._owner)

    def command(self, seeded: Seeded, created: datetime, **changes: Any) -> str:
        values: dict[str, Any] = {
            "id": uuid.uuid4(),
            "drone_id": seeded.drone,
            "type": "LAND",
            "payload": {},
            "correlation_id": uuid.uuid4(),
            "status": CommandStatus.SENT,
            "requested_by": seeded.owner,
            "created_at": created,
            "sent_at": created,
        }
        command = Command(**(values | changes))
        self._add(command)
        return str(command.id)

    def mission(self, seeded: Seeded, name: str | None = None) -> str:
        mission = Mission(
            drone_id=seeded.drone,
            state=MissionState.PLANNED,
            waypoints=WAYPOINTS,
            correlation_id=uuid.uuid4(),
            created_by=seeded.owner,
            name=name,
        )
        self._add(mission)
        return str(mission.id)

    def event(self, mission_id: str, ts: datetime, kind: str = "state_changed") -> int:
        event = MissionEvent(
            mission_id=uuid.UUID(mission_id), ts=ts, kind=kind, data={"state": "ACTIVE"}
        )
        self._add(event)
        return event.id

    def _add(self, row: object) -> None:
        with self._skyhaul.db.session() as db:
            db.add(row)
            db.commit()


@pytest.fixture
def rows(skyhaul: Skyhaul) -> Rows:
    """Rows written as a staff user of their own (the logs show anyone's rows to the admin)."""
    return Rows(skyhaul, skyhaul.new_actor(Role.DISPATCHER).user.id)


def _read_log(
    api: SkyhaulApi, which: Which, **query: Query
) -> ApiResponse[CommandLogPage] | ApiResponse[MissionEventLogPage]:
    """One page of ``which`` log."""
    if which == "commands":
        return api.logs.commands(**query)
    return api.logs.mission_events(**query)


def _listed_ids(api: SkyhaulApi, which: Which, **query: Query) -> list[Any]:
    return [entry.id for entry in _read_log(api, which, **query).data.items]


# Permissions.


@pytest.mark.parametrize("which", LISTS)
def test_an_unauthenticated_caller_is_401(skyhaul: Skyhaul, which: Which) -> None:
    response = _read_log(skyhaul.sessions.anonymous(), which)

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.error == "unauthorized"


@pytest.mark.parametrize("which", LISTS)
@pytest.mark.parametrize("role", [Role.VIEWER, Role.DISPATCHER, Role.VISITOR])
def test_every_role_but_admin_is_refused_with_403(
    skyhaul_with_sandboxes: SkyhaulWithSandboxes, role: Role, which: Which
) -> None:
    sky = skyhaul_with_sandboxes
    api = sky.new_visitor().api if role is Role.VISITOR else sky.new_actor(role).api

    response = _read_log(api, which)

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert response.error == "forbidden"


# The command log.


def test_the_command_log_is_newest_first_and_pages_by_cursor(skyhaul: Skyhaul, rows: Rows) -> None:
    admin = skyhaul.admin
    seeded = rows.drone()
    old, middle, new = (rows.command(seeded, at(s)) for s in (0, 1, 2))

    first = admin.api.logs.commands(drone_id=seeded.drone, limit=2).data
    rest = admin.api.logs.commands(drone_id=seeded.drone, limit=2, cursor=first.next_cursor).data

    assert [item.id for item in first.items] == [new, middle]
    assert ([item.id for item in rest.items], rest.next_cursor) == ([old], None)


def test_a_command_log_entry_is_the_contract_entry_with_namespace_and_duration(
    skyhaul: Skyhaul, rows: Rows
) -> None:
    admin = skyhaul.admin
    seeded = rows.drone()
    rows.command(
        seeded,
        at(0),
        type="GOTO",
        payload={"lat": 32.0, "lon": 34.8, "altitude_m": 30.0},
        status=CommandStatus.NACKED,
        nack_reason="OUT_OF_BOUNDS",
        nack_detail="outside the geofence",
        replied_at=at(0) + timedelta(milliseconds=420),
    )

    # The page's model allows no field the contract does not name, a payload included.
    (entry,) = admin.api.logs.commands(drone_id=seeded.drone).data.items

    assert entry.namespace == seeded.namespace
    assert (entry.status.value, entry.nack_reason) == ("NACKED", "OUT_OF_BOUNDS")
    assert entry.duration_ms == 420


COMMAND_FILTERS: list[tuple[str, dict[str, str], list[int]]] = [
    # (case, query on top of the drone, indexes of the expected rows, newest first)
    ("type", {"command_type": "GOTO"}, [1]),
    ("status", {"status": "ACKED"}, [2]),
    ("since", {"since": at(1).isoformat()}, [2, 1]),
    ("until", {"until": at(1).isoformat()}, [0]),
]


@pytest.mark.parametrize(
    ("case", "query", "expected"), COMMAND_FILTERS, ids=[c[0] for c in COMMAND_FILTERS]
)
def test_the_command_log_narrows_by_each_filter(
    skyhaul: Skyhaul, rows: Rows, case: str, query: dict[str, str], expected: list[int]
) -> None:
    admin = skyhaul.admin
    seeded = rows.drone()
    made = [
        rows.command(seeded, at(0)),
        rows.command(seeded, at(1), type="GOTO"),
        rows.command(seeded, at(2), status=CommandStatus.ACKED),
    ]

    found = _listed_ids(admin.api, "commands", drone_id=seeded.drone, **query)

    assert found == [made[i] for i in expected], case


def test_the_command_log_narrows_by_drone(skyhaul: Skyhaul, rows: Rows) -> None:
    admin = skyhaul.admin
    mine, other = rows.drone(), rows.drone()
    wanted = rows.command(mine, at(0))
    rows.command(other, at(0))

    assert _listed_ids(admin.api, "commands", drone_id=mine.drone) == [wanted]


BAD_QUERIES: list[tuple[Which, dict[str, Query]]] = [
    ("commands", {"command_type": "FLY"}),
    ("commands", {"status": "DONE"}),
    ("commands", {"drone_id": "Not A Drone"}),
    ("commands", {"since": "yesterday"}),
    ("commands", {"until": "2026-12-06T10:00:00"}),  # no time zone
    ("commands", {"cursor": "not-a-cursor"}),
    ("mission_events", {"mission_id": "not-a-uuid"}),
    ("mission_events", {"kind": "exploded"}),
    ("mission_events", {"drone_id": "Not A Drone"}),
    ("mission_events", {"since": "yesterday"}),
    ("mission_events", {"limit": "many"}),
]


@pytest.mark.parametrize(
    ("which", "query"), BAD_QUERIES, ids=[f"{w}-{next(iter(q))}" for w, q in BAD_QUERIES]
)
def test_a_bad_query_value_is_a_400_that_does_not_echo_it(
    skyhaul: Skyhaul, which: Which, query: dict[str, Query]
) -> None:
    admin = skyhaul.admin
    response = _read_log(admin.api, which, **query)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.error in {"bad_request", "bad_cursor"}
    (sent,) = query.values()
    assert str(sent) not in " ".join((response.error, response.detail, *response.fields))


@pytest.mark.parametrize("limit", [0, 201])
@pytest.mark.parametrize("which", LISTS)
def test_a_limit_outside_1_to_200_is_400_as_on_alerts(
    skyhaul: Skyhaul, which: Which, limit: int
) -> None:
    admin = skyhaul.admin
    response = _read_log(admin.api, which, limit=limit)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.error == "bad_request"


@pytest.mark.parametrize("which", LISTS)
def test_since_after_until_is_an_empty_page(skyhaul: Skyhaul, rows: Rows, which: Which) -> None:
    admin = skyhaul.admin
    seeded = rows.drone()
    rows.command(seeded, at(1))
    rows.event(rows.mission(seeded), at(1))
    query: dict[str, Query] = {
        "drone_id": seeded.drone,
        "since": at(2).isoformat(),
        "until": at(0).isoformat(),
    }

    page = _read_log(admin.api, which, **query).data

    assert page.items == ()
    assert page.next_cursor is None


OTHER: dict[Which, Which] = {"commands": "mission_events", "mission_events": "commands"}


@pytest.mark.parametrize("which", LISTS)
def test_a_cursor_of_the_other_log_is_400(skyhaul: Skyhaul, rows: Rows, which: Which) -> None:
    admin = skyhaul.admin
    seeded = rows.drone()
    mission = rows.mission(seeded)
    for second in (0, 1):
        rows.command(seeded, at(second))
        rows.event(mission, at(second))
    cursor = _read_log(admin.api, OTHER[which], drone_id=seeded.drone, limit=1).data.next_cursor

    response = _read_log(admin.api, which, cursor=cursor)

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert response.error == "bad_cursor"


def test_commands_with_the_same_timestamp_page_by_id_across_the_boundary(
    skyhaul: Skyhaul, rows: Rows
) -> None:
    admin = skyhaul.admin
    seeded = rows.drone()
    made = [uuid.UUID(rows.command(seeded, at(0))) for _ in range(3)]
    expected = [str(i) for i in sorted(made, reverse=True)]  # Postgres orders uuids as bytes

    first = admin.api.logs.commands(drone_id=seeded.drone, limit=2).data
    rest = admin.api.logs.commands(drone_id=seeded.drone, limit=2, cursor=first.next_cursor).data

    assert [item.id for item in first.items + rest.items] == expected
    assert rest.next_cursor is None


def test_a_removed_missions_commands_stay_in_the_command_log(skyhaul: Skyhaul, rows: Rows) -> None:
    dispatcher = skyhaul.dispatcher
    admin = skyhaul.admin
    seeded = rows.drone()
    mission = rows.mission(seeded)
    command = rows.command(seeded, at(0), mission_id=uuid.UUID(mission))

    assert dispatcher.api.missions.remove(mission).status_code == HTTPStatus.NO_CONTENT

    (entry,) = admin.api.logs.commands(drone_id=seeded.drone).data.items
    assert (entry.id, entry.mission_id) == (command, mission)


# The mission event log.


def test_the_mission_event_log_is_newest_first_and_pages_by_cursor(
    skyhaul: Skyhaul, rows: Rows
) -> None:
    admin = skyhaul.admin
    mission = rows.mission(rows.drone())
    old, middle, new = (rows.event(mission, at(s)) for s in (0, 1, 2))

    first = admin.api.logs.mission_events(mission_id=mission, limit=2).data
    rest = admin.api.logs.mission_events(mission_id=mission, limit=2, cursor=first.next_cursor).data

    assert [item.id for item in first.items] == [new, middle]
    assert ([item.id for item in rest.items], rest.next_cursor) == ([old], None)


def test_events_with_the_same_timestamp_page_by_id_across_the_boundary(
    skyhaul: Skyhaul, rows: Rows
) -> None:
    admin = skyhaul.admin
    mission = rows.mission(rows.drone())
    made = [rows.event(mission, at(0)) for _ in range(3)]

    first = admin.api.logs.mission_events(mission_id=mission, limit=2).data
    rest = admin.api.logs.mission_events(mission_id=mission, limit=2, cursor=first.next_cursor).data

    assert [item.id for item in first.items + rest.items] == sorted(made, reverse=True)
    assert rest.next_cursor is None


def test_a_mission_event_entry_carries_its_missions_name_drone_and_namespace(
    skyhaul: Skyhaul, rows: Rows
) -> None:
    admin = skyhaul.admin
    seeded = rows.drone()
    mission = rows.mission(seeded, name="Harbour run")
    rows.event(mission, at(0), kind="created")

    # The page's model allows no field the contract does not name.
    (entry,) = admin.api.logs.mission_events(mission_id=mission).data.items

    assert (entry.mission_name, entry.drone_id, entry.namespace, entry.kind) == (
        "Harbour run",
        seeded.drone,
        seeded.namespace,
        "created",
    )
    assert entry.data == {"state": "ACTIVE"}


EVENT_FILTERS: list[tuple[str, dict[str, str], list[int]]] = [
    # (case, query on top of the drone, indexes of the expected events, newest first)
    ("kind", {"kind": "renamed"}, [1]),
    ("since", {"since": at(1).isoformat()}, [2, 1]),
    ("until", {"until": at(1).isoformat()}, [0]),
]


@pytest.mark.parametrize(
    ("case", "query", "expected"), EVENT_FILTERS, ids=[c[0] for c in EVENT_FILTERS]
)
def test_the_mission_event_log_narrows_by_each_filter(
    skyhaul: Skyhaul, rows: Rows, case: str, query: dict[str, str], expected: list[int]
) -> None:
    admin = skyhaul.admin
    seeded = rows.drone()
    mission = rows.mission(seeded)
    events = [
        rows.event(mission, at(0)),
        rows.event(mission, at(1), kind="renamed"),
        rows.event(mission, at(2)),
    ]

    found = _listed_ids(admin.api, "mission_events", drone_id=seeded.drone, **query)

    assert found == [events[i] for i in expected], case


def test_the_mission_event_log_narrows_by_mission(skyhaul: Skyhaul, rows: Rows) -> None:
    admin = skyhaul.admin
    seeded = rows.drone()
    mission, other = rows.mission(seeded), rows.mission(seeded)
    wanted = rows.event(mission, at(0))
    rows.event(other, at(0))

    assert _listed_ids(admin.api, "mission_events", mission_id=mission) == [wanted]


def test_the_mission_event_log_narrows_by_drone(skyhaul: Skyhaul, rows: Rows) -> None:
    admin = skyhaul.admin
    mine, other = rows.drone(), rows.drone()
    wanted = rows.event(rows.mission(mine), at(0))
    rows.event(rows.mission(other), at(0))

    assert _listed_ids(admin.api, "mission_events", drone_id=mine.drone) == [wanted]


def test_events_of_a_removed_mission_are_never_listed(skyhaul: Skyhaul, rows: Rows) -> None:
    dispatcher = skyhaul.dispatcher
    admin = skyhaul.admin
    seeded = rows.drone()
    kept, removed = rows.mission(seeded), rows.mission(seeded)
    wanted = rows.event(kept, at(0))
    rows.event(removed, at(1))

    assert dispatcher.api.missions.remove(removed).status_code == HTTPStatus.NO_CONTENT

    assert _listed_ids(admin.api, "mission_events", drone_id=seeded.drone) == [wanted]


# Namespaces.


@pytest.fixture
def own_sandbox(skyhaul: Skyhaul) -> Iterator[tuple[SkyhaulApi, str]]:
    """An admin with a RUNNING sandbox row of their own (no simulator: only tenancy reads
    it), stopped again after the test."""
    admin = skyhaul.admin
    namespace = skyhaul.seed.add_sandbox(admin.user.id, SandboxState.RUNNING).namespace
    yield admin.api, namespace
    with skyhaul.db.session() as db:
        db.execute(
            update(Sandbox).where(Sandbox.namespace == namespace).values(state=SandboxState.STOPPED)
        )
        db.commit()


def test_an_admin_sees_their_own_sandbox_in_both_logs(
    rows: Rows, own_sandbox: tuple[SkyhaulApi, str]
) -> None:
    admin, namespace = own_sandbox
    seeded = rows.drone(namespace)
    command = rows.command(seeded, at(0))
    event = rows.event(rows.mission(seeded), at(0))

    assert _listed_ids(admin, "commands", drone_id=seeded.drone) == [command]
    assert _listed_ids(admin, "mission_events", drone_id=seeded.drone) == [event]


def test_another_users_sandbox_matches_nothing_even_when_asked_for_by_name(
    skyhaul: Skyhaul, rows: Rows
) -> None:
    admin = skyhaul.admin
    # A sandbox namespace whose row names someone else as owner: not the admin's.
    other = skyhaul.seed.add_sandbox(skyhaul.new_actor(Role.VIEWER).user.id, SandboxState.STOPPED)
    seeded = rows.drone(other.namespace)
    rows.command(seeded, at(0))
    mission = rows.mission(seeded)
    rows.event(mission, at(0))

    assert _listed_ids(admin.api, "commands", drone_id=seeded.drone) == []
    assert _listed_ids(admin.api, "mission_events", mission_id=mission) == []
