"""Time to destination on planned steps (ADR 0025): which steps get one, from which inputs."""

from collections.abc import Iterator
from dataclasses import replace
from typing import Any
from uuid import uuid4

import httpx
import pytest
import redis
from skyhaul_contracts.eta import Point
from skyhaul_copilot.access import Owner
from skyhaul_copilot.proposals import Proposals
from skyhaul_copilot.snapshot import Drone, Flight, Snapshot
from skyhaul_copilot.steps import Step, plan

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
        return httpx.Response(200, json={"items": []})

    with httpx.Client(base_url="http://fleet/", transport=httpx.MockTransport(respond)) as client:
        yield client


@pytest.fixture
def patrolling() -> Iterator[httpx.Client]:
    """A fleet where the drone flies an ACTIVE mission."""
    mission = {"id": str(uuid4()), "drone_id": DRONE, "state": "ACTIVE"}

    def respond(request: httpx.Request) -> httpx.Response:
        active = request.url.params.get("state") == "ACTIVE"
        return httpx.Response(200, json={"items": [mission] if active else []})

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
