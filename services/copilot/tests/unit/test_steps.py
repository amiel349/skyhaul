"""Planned steps (ADR 0022, ADR 0025): preconditions, conflicts and time to destination."""

import json
from collections.abc import Iterator
from dataclasses import replace
from http import HTTPStatus
from pathlib import Path
from typing import Any, get_args
from uuid import uuid4

import httpx
import pytest
import redis
from skyhaul_contracts.eta import Point
from skyhaul_copilot.access import Owner
from skyhaul_copilot.proposals import Proposals
from skyhaul_copilot.snapshot import Drone, Flight, Snapshot
from skyhaul_copilot.steps import (
    ConflictingIntents,
    Operation,
    PlanUnavailable,
    Step,
    UnknownMission,
    plan,
)

DRONE = "sbaaaaaaaaaa-d001"
# Azrieli Towers is 0.009 degrees north of SOUTH: 1000.75 m, 200 s at 5 m/s.
SOUTH = Point(32.065, 34.7912)
AZRIELI = Point(32.0740, 34.7912)
SLOW = Flight(SOUTH, 40.0, SOUTH, 5.0, None)


def drone(state: str = "HOVERING", flight: Flight | None = SLOW, link: str = "UP") -> Drone:
    return Drone(DRONE, "Courier 1", {"flight_state": state, "link": link}, flight)


@pytest.fixture
def fleet() -> Iterator[httpx.Client]:
    """A fleet with no live mission for the drone."""

    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(HTTPStatus.OK, json={"items": []})

    with httpx.Client(base_url="http://fleet/", transport=httpx.MockTransport(respond)) as client:
        yield client


@pytest.fixture
def patrolling() -> Iterator[httpx.Client]:
    """A fleet where the drone flies an ACTIVE mission."""
    mission = {"id": str(uuid4()), "drone_id": DRONE, "state": "ACTIVE"}

    def respond(request: httpx.Request) -> httpx.Response:
        active = request.url.params.get("state") == "ACTIVE"
        return httpx.Response(HTTPStatus.OK, json={"items": [mission] if active else []})

    with httpx.Client(base_url="http://fleet/", transport=httpx.MockTransport(respond)) as client:
        yield client


def cards(fleet: httpx.Client, flying: Drone, action: dict[str, Any]) -> list[dict[str, object]]:
    steps = plan(fleet, Snapshot((flying,)), [{"drone_id": DRONE, **action}])
    return [step.display() for step in steps]


def fly_to_azrieli() -> dict[str, Any]:
    return {"type": "fly_to", "place_id": "azrieli-towers"}


def test_a_goto_shows_the_time_at_the_drone_s_cruise_speed(fleet: httpx.Client) -> None:
    (card,) = cards(fleet, drone(), fly_to_azrieli())

    assert (card["operation"], card["eta_s"], "stop_eta_s" in card) == ("goto", 200, False)


def test_a_launch_from_the_ground_adds_the_climb_and_lists_its_stop(fleet: httpx.Client) -> None:
    (card,) = cards(fleet, drone("LANDED"), fly_to_azrieli())

    # 200 s of flight plus 40 m at 3 m/s.
    assert (card["eta_s"], card["stop_eta_s"]) == (213, [213])


def test_a_planned_mission_shows_each_stop_and_the_total(fleet: httpx.Client) -> None:
    action = {"type": "plan_mission", "place_ids": ["azrieli-towers", "savidor-station"]}

    (card,) = cards(fleet, drone(), action)

    stops = card["stop_eta_s"]
    assert isinstance(stops, list)
    assert (len(stops), stops[0], card["eta_s"]) == (2, 200, stops[-1])


def test_return_home_flies_home_and_adds_the_descent(fleet: httpx.Client) -> None:
    north = replace(SLOW, position=AZRIELI)

    (card,) = cards(fleet, drone(flight=north), {"type": "return_home"})

    # 200 s back to SOUTH plus 40 m at 2 m/s.
    assert (card["eta_s"], "stop_eta_s" in card) == (220, False)


def test_a_landing_has_no_time(fleet: httpx.Client) -> None:
    (card,) = cards(fleet, drone(), {"type": "land"})

    assert "eta_s" not in card


def test_ending_a_patrol_times_only_the_goto(patrolling: httpx.Client) -> None:
    abort, goto = cards(patrolling, drone("FLYING"), fly_to_azrieli())

    assert ("eta_s" in abort, goto["eta_s"]) == (False, 200)


def test_a_lost_link_has_no_time(fleet: httpx.Client) -> None:
    (card,) = cards(fleet, drone(link="LOST"), fly_to_azrieli())

    assert "eta_s" not in card


def test_a_drone_without_flight_data_has_no_time(fleet: httpx.Client) -> None:
    (card,) = cards(fleet, drone(flight=None), fly_to_azrieli())

    assert "eta_s" not in card


@pytest.mark.parametrize(("remaining_s", "warned"), [(500, True), (600, False)])
def test_the_proposal_warns_when_the_trip_and_way_home_near_the_battery(
    fleet: httpx.Client, monkeypatch: pytest.MonkeyPatch, remaining_s: int, warned: bool
) -> None:
    # 200 s out, 200 s back and a 20 s descent: 420 s, over 80% of 500 but not of 600.
    monkeypatch.setattr(redis.Redis, "time", lambda _self: (1796301000, 0))
    monkeypatch.setattr(redis.Redis, "set", lambda _self, *_a, **_k: True)
    flying = drone(flight=replace(SLOW, est_remaining_s=remaining_s))
    actions = [{"drone_id": DRONE, **fly_to_azrieli()}]
    steps: tuple[Step, ...] = plan(fleet, Snapshot((flying,)), actions)

    proposal = Proposals(redis.Redis()).create(Owner(uuid4(), "sbaaaaaaaaaa", (DRONE,)), [], steps)

    expected = f"Battery may not last the trip: drone {int(DRONE[-3:])}" if warned else None
    assert proposal.get("warning") == expected


OTHER_DRONE = "sbaaaaaaaaaa-d002"
MISSION_ID = "6d1f5c2a-1b7e-4c3d-9a0b-2e4f6a8c0d11"


def mission_fleet(**row: Any) -> httpx.Client:
    """A fleet that knows one mission by ID, with no live mission listed for any drone."""
    mission = {
        "id": MISSION_ID,
        "drone_id": DRONE,
        "state": "PLANNED",
        "name": "Harbor\nloop",
        "waypoints": [{"lat": AZRIELI.lat, "lon": AZRIELI.lon, "altitude_m": 40.0}],
        **row,
    }

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"/missions/{MISSION_ID}":
            return httpx.Response(HTTPStatus.OK, json=mission)
        if request.url.path.startswith("/missions/"):
            return httpx.Response(HTTPStatus.NOT_FOUND, json={"error": "not_found"})
        return httpx.Response(HTTPStatus.OK, json={"items": []})

    return httpx.Client(base_url="http://fleet/", transport=httpx.MockTransport(respond))


def start() -> dict[str, Any]:
    return {"type": "start_mission", "mission_id": MISSION_ID}


@pytest.mark.parametrize(("state", "arms"), [("LANDED", True), ("ARMED", False)])
def test_takeoff_arms_a_landed_drone_first(fleet: httpx.Client, state: str, arms: bool) -> None:
    (step,) = plan(fleet, Snapshot((drone(state),)), [{"type": "takeoff", "drone_id": DRONE}])

    assert (step.operation, step.arms_drone, "eta_s" in step.display()) == ("takeoff", arms, False)


@pytest.mark.parametrize("state", ["HOVERING", "LANDING"])
def test_takeoff_needs_a_drone_on_the_ground(fleet: httpx.Client, state: str) -> None:
    with pytest.raises(PlanUnavailable):
        plan(fleet, Snapshot((drone(state),)), [{"type": "takeoff", "drone_id": DRONE}])


def test_a_speed_change_goes_first_and_times_the_flight_at_the_new_speed(
    fleet: httpx.Client,
) -> None:
    actions = [
        {"type": "fly_to", "drone_id": DRONE, "place_id": "azrieli-towers"},
        {"type": "set_speed", "drone_id": DRONE, "speed_mps": 10},
    ]

    speed, goto = plan(fleet, Snapshot((drone(),)), actions)

    # 1000 m at 10 m/s instead of the 5 m/s cruise.
    assert (speed.operation, speed.speed_mps, goto.eta.eta_s) == ("set_speed", 10.0, 100)


@pytest.mark.parametrize(
    "second",
    [
        {"type": "land", "drone_id": DRONE},
        {"type": "set_speed", "drone_id": DRONE, "speed_mps": 3},
        {"type": "abort_mission", "mission_id": MISSION_ID},
    ],
    ids=["two-movements", "two-speeds", "movement-and-mission-abort"],
)
def test_conflicting_actions_for_one_drone_are_rejected(second: dict[str, Any]) -> None:
    first = (
        {"type": "set_speed", "drone_id": DRONE, "speed_mps": 4}
        if second["type"] == "set_speed"
        else {"type": "return_home", "drone_id": DRONE}
    )
    with mission_fleet(state="ACTIVE") as fleet, pytest.raises(ConflictingIntents):
        plan(fleet, Snapshot((drone(),)), [first, second])


def test_start_mission_launches_a_planned_mission_with_its_stop_times() -> None:
    with mission_fleet() as fleet:
        (step,) = plan(fleet, Snapshot((drone("LANDED"),)), [start()])

    assert (step.operation, str(step.mission_id), step.arms_drone) == (
        "start_mission",
        MISSION_ID,
        True,
    )
    # The cleaned owner's name, on one line; 200 s plus the 40 m climb.
    assert '"Harbor loop"' in step.description
    assert (step.display()["eta_s"], step.display()["stop_eta_s"]) == (213, [213])


@pytest.mark.parametrize(
    ("row", "state"),
    [({"state": "COMPLETED"}, "LANDED"), ({}, "RETURNING")],
    ids=["mission-not-planned", "drone-returning"],
)
def test_start_mission_needs_a_planned_mission_and_a_steady_drone(
    row: dict[str, Any], state: str
) -> None:
    with mission_fleet(**row) as fleet, pytest.raises(PlanUnavailable):
        plan(fleet, Snapshot((drone(state),)), [start()])


@pytest.mark.parametrize(
    "mission",
    [MISSION_ID.replace("6d1f", "0000"), MISSION_ID],
    ids=["missing-or-foreign", "another-sandbox-drone"],
)
def test_a_mission_outside_the_sandbox_is_unknown(mission: str) -> None:
    with mission_fleet(drone_id=OTHER_DRONE) as fleet, pytest.raises(UnknownMission):
        plan(fleet, Snapshot((drone("LANDED"),)), [{**start(), "mission_id": mission}])


def test_abort_mission_returns_the_drone_home() -> None:
    action = {"type": "abort_mission", "mission_id": MISSION_ID}
    with mission_fleet(state="ACTIVE") as fleet:
        (step,) = plan(fleet, Snapshot((drone("FLYING"),)), [action])

    assert (step.operation, str(step.mission_id), "eta_s" in step.display()) == (
        "abort_return_home",
        MISSION_ID,
        True,
    )


def test_abort_mission_needs_a_live_mission() -> None:
    action = {"type": "abort_mission", "mission_id": MISSION_ID}
    with mission_fleet() as fleet, pytest.raises(PlanUnavailable):
        plan(fleet, Snapshot((drone("FLYING"),)), [action])


def test_all_ten_drones_can_go_home_in_one_plan(fleet: httpx.Client) -> None:
    drones = tuple(replace(drone(), id=f"sbaaaaaaaaaa-d{number:03d}") for number in range(1, 11))
    actions = [{"type": "return_home", "drone_id": item.id} for item in drones]

    steps = plan(fleet, Snapshot(drones), actions)

    assert [step.drone_id for step in steps] == [item.id for item in drones]


def test_every_planned_operation_is_in_the_copilot_contract() -> None:
    api = json.loads(Path("contracts/openapi/copilot-api.v1.json").read_text())
    listed = api["components"]["schemas"]["Step"]["properties"]["operation"]["enum"]

    assert set(get_args(Operation)) == set(listed)


def test_a_flight_to_the_map_pin_names_the_point_and_flies_there(fleet: httpx.Client) -> None:
    pin = Point(32.0812345, 34.8034)
    action = {"type": "fly_to", "drone_id": DRONE, "place_id": "map-pin"}

    (step,) = plan(fleet, Snapshot((drone(),), map_pin=pin), [action])

    assert step.description == (
        "Fly Courier 1 to the point you picked on the map (32.0812, 34.8034) at 40 m."
    )
    assert step.identity()["waypoints"] == [{"lat": pin.lat, "lon": pin.lon, "altitude_m": 40.0}]


def test_the_map_pin_cannot_be_planned_without_a_point(fleet: httpx.Client) -> None:
    action = {"type": "plan_mission", "drone_id": DRONE, "place_ids": ["map-pin"]}

    with pytest.raises(PlanUnavailable):
        plan(fleet, Snapshot((drone(),)), [action])
