"""The model's facts: every number comes from the server, and untrusted text stays bounded."""

import json
from dataclasses import replace

from skyhaul_contracts.eta import Point
from skyhaul_copilot.context import model_context
from skyhaul_copilot.places import PLACES
from skyhaul_copilot.snapshot import Drone, DroneMissions, Flight, MissionFacts, Snapshot

AZRIELI = Point(PLACES["azrieli-towers"].lat, PLACES["azrieli-towers"].lon)
SARONA = Point(PLACES["sarona-market"].lat, PLACES["sarona-market"].lon)
# 0.009 degrees south of Azrieli Towers: 1000 m, 200 s at 5 m/s.
SOUTH = Point(AZRIELI.lat - 0.009, AZRIELI.lon)
MISSION = "0a1b2c3d-0000-4000-8000-00000000abcd"


def drone(
    number: int = 1, state: str = "FLYING", link: str = "UP", position: Point = SOUTH
) -> Drone:
    flight = Flight(position, 40.0, Point(32.05, 34.8), 5.0, 1530, AZRIELI, 4.96)
    state_facts = {"flight_state": state, "link": link, "battery_pct": 80}
    return Drone(f"sbaaaaaaaaaa-d{number:03d}", "Courier", state_facts, flight)


def facts(snapshot: Snapshot, index: int = 0) -> dict[str, object]:
    drones = model_context(snapshot)["drones"]
    assert isinstance(drones, list)
    return dict(drones[index])


def test_the_target_time_is_the_servers_number() -> None:
    assert facts(Snapshot((drone(),)))["target"] == {
        "distance_m": 1000,
        "place": "azrieli-towers",
        "eta_s": 200,
        "eta": "about 3 min",
    }


def test_position_speed_and_battery_minutes_are_rounded_by_the_server() -> None:
    drone_facts = facts(Snapshot((drone(),)))

    assert drone_facts["position"] == {
        "lat": round(SOUTH.lat, 5),
        "lon": SOUTH.lon,
        "altitude_m": 40,
        "ground_speed_mps": 5.0,
    }
    assert (drone_facts["cruise_mps"], drone_facts["battery_minutes_left"]) == (5.0, 25)


def test_a_lost_link_gives_last_known_values_and_no_times() -> None:
    drone_facts = facts(Snapshot((drone(link="LOST"),)))

    assert "to_places" not in drone_facts
    assert "eta" not in json.dumps(drone_facts)
    assert drone_facts["last_known"] is True
    assert "ground_speed_mps" not in drone_facts["position"]


def test_the_active_mission_has_its_next_stop_and_end_times() -> None:
    mission = MissionFacts("Patrol north", (SARONA, AZRIELI), 1)
    snapshot = Snapshot((drone(),), missions={"sbaaaaaaaaaa-d001": DroneMissions(mission)})

    active = facts(snapshot)["active_mission"]

    assert active == {
        "state": "ACTIVE",
        "next_stop": 2,
        "stops": 2,
        "name": mission.name,
        "next_stop_place": "azrieli-towers",
        "next_stop_eta": "about 3 min",
        "end_eta": "about 3 min",
    }


def test_planned_missions_are_listed_by_id_name_and_size() -> None:
    first = MissionFacts("Morning run", (SARONA,), id=MISSION)
    planned = (first, MissionFacts(None, (SARONA, AZRIELI)))
    missions = {"sbaaaaaaaaaa-d001": DroneMissions(planned=planned, more_planned=True)}

    drone_facts = facts(Snapshot((drone(),), missions=missions))

    # The id lets the model name the mission in start_mission.
    assert drone_facts["planned_missions"] == [
        {"stops": 1, "id": MISSION, "name": "Morning run"},
        {"stops": 2},
    ]
    assert drone_facts["more_planned_missions"] is True


def test_the_active_mission_carries_its_id_for_abort_mission() -> None:
    mission = MissionFacts(None, (SARONA,), id=MISSION)
    snapshot = Snapshot((drone(),), missions={"sbaaaaaaaaaa-d001": DroneMissions(mission)})

    assert facts(snapshot)["active_mission"]["id"] == MISSION  # type: ignore[index]


def test_each_place_names_the_closest_drone() -> None:
    near_sarona = drone(2, position=Point(SARONA.lat - 0.001, SARONA.lon))

    places = model_context(Snapshot((drone(), near_sarona)))["places"]

    assert isinstance(places, list)
    sarona = next(place for place in places if place["id"] == "sarona-market")
    assert sarona["closest_drone"] == "sbaaaaaaaaaa-d002"


def test_ten_full_drones_stay_within_the_context_budget() -> None:
    mission = MissionFacts("m" * 40, (SARONA, AZRIELI), id=MISSION)
    planned = DroneMissions(mission, (mission,) * 3, more_planned=True)
    drones = tuple(replace(drone(number), name="n" * 80) for number in range(1, 11))
    snapshot = Snapshot(drones, missions={item.id: planned for item in drones})

    # About 4 characters per token: under 5,000 tokens for a full sandbox, mission IDs included.
    assert len(json.dumps(model_context(snapshot))) < 20_000
