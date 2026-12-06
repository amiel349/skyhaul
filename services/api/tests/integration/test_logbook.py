"""The Logs reads (ADR 0024) on real Postgres: ``GET /commands`` and ``GET /mission-events``.

Admin only, newest first with keyset paging, every filter, the entries as the contract says,
events of removed missions hidden and nothing of another user's sandbox. Rows are seeded as
the owner in a fresh namespace per test, and every list is narrowed to it (the database is
shared by the whole session), except where a test proves the narrowing itself.
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from api_support.skyhaul_client import Actor, SkyhaulClient
from jsonschema import Draft202012Validator
from skyhaul_api.sandbox import area as geo
from skyhaul_fleet_core.models import (
    Command,
    CommandStatus,
    Drone,
    Mission,
    MissionEvent,
    MissionState,
    Role,
    Sandbox,
    SandboxState,
    User,
)
from sqlalchemy import update
from sqlalchemy.orm import Session
from werkzeug.test import TestResponse

pytestmark = pytest.mark.integration

T0 = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
WAYPOINTS = [{"lat": 32.0, "lon": 34.8, "altitude_m": 30.0}]


def at(seconds: int) -> datetime:
    return T0 + timedelta(seconds=seconds)


@dataclass(frozen=True)
class Seeded:
    """One drone in a fresh namespace, and the rows a test added to it."""

    drone: str
    namespace: str
    user: User


@pytest.fixture
def seed(db_session: Session, admin: Actor) -> Callable[..., Seeded]:
    """A drone in a fresh namespace (or in ``namespace``), owned for its rows by the admin."""

    def make(namespace: str | None = None) -> Seeded:
        namespace = namespace or f"lg{secrets.token_hex(4)}"
        drone = f"{namespace}-d001"
        db_session.add(Drone(id=drone, name="Log drone", home_lat=32.0, home_lon=34.8))
        db_session.commit()
        return Seeded(drone, namespace, admin.user)

    return make


def add_command(session: Session, seeded: Seeded, created: datetime, **changes: Any) -> Command:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "drone_id": seeded.drone,
        "type": "LAND",
        "payload": {},
        "correlation_id": uuid.uuid4(),
        "status": CommandStatus.SENT,
        "requested_by": seeded.user.id,
        "created_at": created,
        "sent_at": created,
    }
    command = Command(**(values | changes))
    session.add(command)
    session.commit()
    return command


def add_mission(session: Session, seeded: Seeded, name: str | None = None) -> Mission:
    mission = Mission(
        drone_id=seeded.drone,
        state=MissionState.PLANNED,
        waypoints=WAYPOINTS,
        correlation_id=uuid.uuid4(),
        created_by=seeded.user.id,
        name=name,
    )
    session.add(mission)
    session.commit()
    return mission


def add_event(session: Session, mission: Mission, ts: datetime, kind: str = "state_changed") -> int:
    event = MissionEvent(mission_id=mission.id, ts=ts, kind=kind, data={"state": "ACTIVE"})
    session.add(event)
    session.commit()
    return event.id


def body(response: TestResponse) -> dict[str, Any]:
    assert response.status_code == 200, response.get_json()
    data: dict[str, Any] = response.get_json()
    return data


def ids(response: TestResponse) -> list[Any]:
    return [item["id"] for item in body(response)["items"]]


@pytest.fixture
def own_sandbox(db_session: Session, admin: Actor) -> Iterator[str]:
    """A RUNNING sandbox row of the admin's own (no simulator: only tenancy reads it),
    stopped again after the test."""
    namespace = geo.new_namespace()
    db_session.add(
        Sandbox(
            user_id=admin.user.id,
            namespace=namespace,
            state=SandboxState.RUNNING,
            drone_count=1,
            options={"positions": [], "patrols": False},
        )
    )
    db_session.commit()
    yield namespace
    db_session.execute(
        update(Sandbox).where(Sandbox.namespace == namespace).values(state=SandboxState.STOPPED)
    )
    db_session.commit()


@pytest.fixture
def page_validator(contract: dict[str, Any]) -> Callable[[str], Draft202012Validator]:
    def make(name: str) -> Draft202012Validator:
        schema = contract["components"]["schemas"][name]
        return Draft202012Validator({**schema, "components": contract["components"]})

    return make


LISTS = ["commands", "mission_events"]


def call(client: SkyhaulClient, which: str, query: dict[str, str | int]) -> TestResponse:
    api = client.logs
    return api.commands(query=query) if which == "commands" else api.mission_events(query=query)


# Permissions.


@pytest.mark.parametrize("which", LISTS)
def test_an_unauthenticated_caller_is_401(api: SkyhaulClient, which: str) -> None:
    assert call(api, which, {}).status_code == 401


@pytest.mark.parametrize("which", LISTS)
@pytest.mark.parametrize("role", [Role.VIEWER, Role.DISPATCHER, Role.VISITOR])
def test_every_role_but_admin_is_refused_with_403(
    make_actor: Callable[[Role], Actor], role: Role, which: str
) -> None:
    response = call(make_actor(role).client, which, {})
    assert (response.status_code, response.get_json()["error"]) == (403, "forbidden")


# The command log.


def test_the_command_log_is_newest_first_and_pages_by_cursor(
    admin: Actor, db_session: Session, seed: Callable[..., Seeded]
) -> None:
    seeded = seed()
    old, middle, new = (str(add_command(db_session, seeded, at(s)).id) for s in (0, 1, 2))
    first = body(admin.client.logs.commands(query={"drone_id": seeded.drone, "limit": 2}))
    assert [item["id"] for item in first["items"]] == [new, middle]
    query = {"drone_id": seeded.drone, "limit": 2, "cursor": first["next_cursor"]}
    rest = body(admin.client.logs.commands(query=query))
    assert ([item["id"] for item in rest["items"]], rest["next_cursor"]) == ([old], None)


def test_a_command_log_entry_is_the_contract_entry_with_namespace_and_duration(
    admin: Actor,
    db_session: Session,
    seed: Callable[..., Seeded],
    page_validator: Callable[[str], Draft202012Validator],
) -> None:
    seeded = seed()
    add_command(
        db_session,
        seeded,
        at(0),
        type="GOTO",
        payload={"lat": 32.0, "lon": 34.8, "altitude_m": 30.0},
        status=CommandStatus.NACKED,
        nack_reason="OUT_OF_BOUNDS",
        nack_detail="outside the geofence",
        replied_at=at(0) + timedelta(milliseconds=420),
    )
    page = body(admin.client.logs.commands(query={"drone_id": seeded.drone}))
    assert not list(page_validator("CommandLogPage").iter_errors(page))
    (entry,) = page["items"]
    assert entry["namespace"] == seeded.namespace
    assert (entry["status"], entry["nack_reason"]) == ("NACKED", "OUT_OF_BOUNDS")
    assert entry["duration_ms"] == 420
    assert "payload" not in entry


COMMAND_FILTERS: list[tuple[str, dict[str, str], list[int]]] = [
    # (case, query on top of the drone, indexes of the expected rows, newest first)
    ("type", {"type": "GOTO"}, [1]),
    ("status", {"status": "ACKED"}, [2]),
    ("since", {"since": at(1).isoformat()}, [2, 1]),
    ("until", {"until": at(1).isoformat()}, [0]),
]


@pytest.mark.parametrize(
    ("case", "query", "expected"), COMMAND_FILTERS, ids=[c[0] for c in COMMAND_FILTERS]
)
def test_the_command_log_narrows_by_each_filter(
    admin: Actor,
    db_session: Session,
    seed: Callable[..., Seeded],
    case: str,
    query: dict[str, str],
    expected: list[int],
) -> None:
    seeded = seed()
    rows = [
        add_command(db_session, seeded, at(0)),
        add_command(db_session, seeded, at(1), type="GOTO"),
        add_command(db_session, seeded, at(2), status=CommandStatus.ACKED),
    ]
    listed = ids(admin.client.logs.commands(query={"drone_id": seeded.drone, **query}))
    assert listed == [str(rows[i].id) for i in expected], case


def test_the_command_log_narrows_by_drone(
    admin: Actor, db_session: Session, seed: Callable[..., Seeded]
) -> None:
    mine, other = seed(), seed()
    wanted = str(add_command(db_session, mine, at(0)).id)
    add_command(db_session, other, at(0))
    assert ids(admin.client.logs.commands(query={"drone_id": mine.drone})) == [wanted]


BAD_QUERIES: list[tuple[str, dict[str, str | int]]] = [
    ("commands", {"type": "FLY"}),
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
    admin: Actor, which: str, query: dict[str, str | int]
) -> None:
    response = call(admin.client, which, query)
    assert response.status_code == 400
    assert response.get_json()["error"] in {"bad_request", "bad_cursor"}
    assert str(next(iter(query.values()))) not in response.get_data(as_text=True)


@pytest.mark.parametrize("limit", [0, 201])
@pytest.mark.parametrize("which", LISTS)
def test_a_limit_outside_1_to_200_is_400_as_on_alerts(admin: Actor, which: str, limit: int) -> None:
    response = call(admin.client, which, {"limit": limit})
    assert (response.status_code, response.get_json()["error"]) == (400, "bad_request")


@pytest.mark.parametrize("which", LISTS)
def test_since_after_until_is_an_empty_page(
    admin: Actor, db_session: Session, seed: Callable[..., Seeded], which: str
) -> None:
    seeded = seed()
    add_command(db_session, seeded, at(1))
    add_event(db_session, add_mission(db_session, seeded), at(1))
    query = {"drone_id": seeded.drone, "since": at(2).isoformat(), "until": at(0).isoformat()}
    assert body(call(admin.client, which, query)) == {"items": [], "next_cursor": None}


OTHER = {"commands": "mission_events", "mission_events": "commands"}


@pytest.mark.parametrize("which", LISTS)
def test_a_cursor_of_the_other_log_is_400(
    admin: Actor, db_session: Session, seed: Callable[..., Seeded], which: str
) -> None:
    seeded = seed()
    mission = add_mission(db_session, seeded)
    for second in (0, 1):
        add_command(db_session, seeded, at(second))
        add_event(db_session, mission, at(second))
    other = body(call(admin.client, OTHER[which], {"drone_id": seeded.drone, "limit": 1}))
    response = call(admin.client, which, {"cursor": other["next_cursor"]})
    assert (response.status_code, response.get_json()["error"]) == (400, "bad_cursor")


def test_commands_with_the_same_timestamp_page_by_id_across_the_boundary(
    admin: Actor, db_session: Session, seed: Callable[..., Seeded]
) -> None:
    seeded = seed()
    made = [add_command(db_session, seeded, at(0)).id for _ in range(3)]
    expected = [str(i) for i in sorted(made, reverse=True)]  # Postgres orders uuids as bytes
    first = body(admin.client.logs.commands(query={"drone_id": seeded.drone, "limit": 2}))
    query = {"drone_id": seeded.drone, "limit": 2, "cursor": first["next_cursor"]}
    rest = body(admin.client.logs.commands(query=query))
    assert [item["id"] for item in first["items"] + rest["items"]] == expected
    assert rest["next_cursor"] is None


def test_a_removed_missions_commands_stay_in_the_command_log(
    admin: Actor, dispatcher: Actor, db_session: Session, seed: Callable[..., Seeded]
) -> None:
    seeded = seed()
    mission = add_mission(db_session, seeded)
    command = add_command(db_session, seeded, at(0), mission_id=mission.id)
    assert dispatcher.client.mission.remove(mission.id).status_code == 204
    (entry,) = body(admin.client.logs.commands(query={"drone_id": seeded.drone}))["items"]
    assert (entry["id"], entry["mission_id"]) == (str(command.id), str(mission.id))


# The mission event log.


def test_the_mission_event_log_is_newest_first_and_pages_by_cursor(
    admin: Actor, db_session: Session, seed: Callable[..., Seeded]
) -> None:
    seeded = seed()
    mission = add_mission(db_session, seeded)
    old, middle, new = (add_event(db_session, mission, at(s)) for s in (0, 1, 2))
    query: dict[str, str | int] = {"mission_id": str(mission.id), "limit": 2}
    first = body(admin.client.logs.mission_events(query=query))
    assert [item["id"] for item in first["items"]] == [new, middle]
    rest = body(admin.client.logs.mission_events(query=query | {"cursor": first["next_cursor"]}))
    assert ([item["id"] for item in rest["items"]], rest["next_cursor"]) == ([old], None)


def test_events_with_the_same_timestamp_page_by_id_across_the_boundary(
    admin: Actor, db_session: Session, seed: Callable[..., Seeded]
) -> None:
    seeded = seed()
    mission = add_mission(db_session, seeded)
    made = [add_event(db_session, mission, at(0)) for _ in range(3)]
    query: dict[str, str | int] = {"mission_id": str(mission.id), "limit": 2}
    first = body(admin.client.logs.mission_events(query=query))
    rest = body(admin.client.logs.mission_events(query=query | {"cursor": first["next_cursor"]}))
    assert [item["id"] for item in first["items"] + rest["items"]] == sorted(made, reverse=True)
    assert rest["next_cursor"] is None


def test_a_mission_event_entry_carries_its_missions_name_drone_and_namespace(
    admin: Actor,
    db_session: Session,
    seed: Callable[..., Seeded],
    page_validator: Callable[[str], Draft202012Validator],
) -> None:
    seeded = seed()
    mission = add_mission(db_session, seeded, name="Harbour run")
    add_event(db_session, mission, at(0), kind="created")
    page = body(admin.client.logs.mission_events(query={"mission_id": str(mission.id)}))
    assert not list(page_validator("MissionEventLogPage").iter_errors(page))
    (entry,) = page["items"]
    assert {k: entry[k] for k in ("mission_name", "drone_id", "namespace", "kind")} == {
        "mission_name": "Harbour run",
        "drone_id": seeded.drone,
        "namespace": seeded.namespace,
        "kind": "created",
    }
    assert entry["data"] == {"state": "ACTIVE"}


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
    admin: Actor,
    db_session: Session,
    seed: Callable[..., Seeded],
    case: str,
    query: dict[str, str],
    expected: list[int],
) -> None:
    seeded = seed()
    mission = add_mission(db_session, seeded)
    events = [
        add_event(db_session, mission, at(0)),
        add_event(db_session, mission, at(1), kind="renamed"),
        add_event(db_session, mission, at(2)),
    ]
    listed = ids(admin.client.logs.mission_events(query={"drone_id": seeded.drone, **query}))
    assert listed == [events[i] for i in expected], case


def test_the_mission_event_log_narrows_by_mission(
    admin: Actor, db_session: Session, seed: Callable[..., Seeded]
) -> None:
    seeded = seed()
    mission, other = add_mission(db_session, seeded), add_mission(db_session, seeded)
    wanted = add_event(db_session, mission, at(0))
    add_event(db_session, other, at(0))
    query = {"mission_id": str(mission.id)}
    assert ids(admin.client.logs.mission_events(query=query)) == [wanted]


def test_the_mission_event_log_narrows_by_drone(
    admin: Actor, db_session: Session, seed: Callable[..., Seeded]
) -> None:
    mine, other = seed(), seed()
    wanted = add_event(db_session, add_mission(db_session, mine), at(0))
    add_event(db_session, add_mission(db_session, other), at(0))
    assert ids(admin.client.logs.mission_events(query={"drone_id": mine.drone})) == [wanted]


def test_events_of_a_removed_mission_are_never_listed(
    admin: Actor, dispatcher: Actor, db_session: Session, seed: Callable[..., Seeded]
) -> None:
    seeded = seed()
    kept, removed = add_mission(db_session, seeded), add_mission(db_session, seeded)
    wanted = add_event(db_session, kept, at(0))
    add_event(db_session, removed, at(1))
    assert dispatcher.client.mission.remove(removed.id).status_code == 204
    query = {"drone_id": seeded.drone}
    assert ids(admin.client.logs.mission_events(query=query)) == [wanted]


# Namespaces.


def test_an_admin_sees_their_own_sandbox_in_both_logs(
    admin: Actor, db_session: Session, seed: Callable[..., Seeded], own_sandbox: str
) -> None:
    seeded = seed(own_sandbox)
    command = str(add_command(db_session, seeded, at(0)).id)
    event = add_event(db_session, add_mission(db_session, seeded), at(0))
    query = {"drone_id": seeded.drone}
    assert ids(admin.client.logs.commands(query=query)) == [command]
    assert ids(admin.client.logs.mission_events(query=query)) == [event]


def test_another_users_sandbox_matches_nothing_even_when_asked_for_by_name(
    admin: Actor, db_session: Session, seed: Callable[..., Seeded]
) -> None:
    # No sandbox row names the admin as owner: the namespace is someone else's (or nobody's).
    seeded = seed(geo.new_namespace())
    add_command(db_session, seeded, at(0))
    mission = add_mission(db_session, seeded)
    add_event(db_session, mission, at(0))
    assert ids(admin.client.logs.commands(query={"drone_id": seeded.drone})) == []
    assert ids(admin.client.logs.mission_events(query={"mission_id": str(mission.id)})) == []
