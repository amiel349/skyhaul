"""The facts the model gets in its one call (plan section B, ADR 0025).

The server computes every number here with skyhaul_contracts.eta, so the model copies
numbers and never calculates them. The home point and raw drone names stay server-side.
"""

from skyhaul_contracts.eta import Point, distance_m, round_half_up

from skyhaul_copilot.places import MAP_PIN, PLACES, Place
from skyhaul_copilot.snapshot import Drone, MissionFacts, Snapshot
from skyhaul_copilot.steps import drone_estimate, place_estimate

NEAR_M = 100.0
"""A point this close to a catalog place, or to home, is named by it."""
ARRIVING_S = 15


def eta_text(seconds: int, *, live: bool = False) -> str:
    """The same words as the web (web/src/eta/display.ts): a live trip can be "arriving"."""
    if live and seconds < ARRIVING_S:
        return "arriving"
    if seconds < 60:
        return "under 1 min"
    return f"about {round_half_up(seconds / 60)} min"


def _meters(value: float) -> int:
    """To the nearest 10 m: finer is noise for a drone position."""
    return int(round_half_up(value / 10) * 10)


def _place_at(point: Point, home: Point) -> str | None:
    if distance_m(point, home) <= NEAR_M:
        return "home"
    nearest = min(
        PLACES, key=lambda key: distance_m(point, Point(PLACES[key].lat, PLACES[key].lon))
    )
    place = PLACES[nearest]
    return nearest if distance_m(point, Point(place.lat, place.lon)) <= NEAR_M else None


def _target(drone: Drone) -> dict[str, object] | None:
    flight = drone.flight
    if flight is None or flight.target is None:
        return None
    returning = drone.state.get("flight_state") == "RETURNING"
    facts: dict[str, object] = {"distance_m": _meters(distance_m(flight.position, flight.target))}
    if place := _place_at(flight.target, flight.home):
        facts["place"] = place
    estimate = drone_estimate(drone, (flight.target,), lands_at_end=returning)
    if estimate.eta_s is not None:
        facts |= {"eta_s": estimate.eta_s, "eta": eta_text(estimate.eta_s, live=True)}
    return facts


def _active_mission(drone: Drone, mission: MissionFacts) -> dict[str, object]:
    facts: dict[str, object] = {
        "state": "ACTIVE",
        "next_stop": mission.next_index + 1,
        "stops": len(mission.stops),
    }
    if mission.id:
        facts["id"] = mission.id
    if mission.name:
        facts["name"] = mission.name
    if drone.flight is not None and (
        place := _place_at(mission.stops[mission.next_index], drone.flight.home)
    ):
        facts["next_stop_place"] = place
    estimate = drone_estimate(drone, mission.stops[mission.next_index :], lands_at_end=False)
    if estimate.eta_s is not None:
        facts |= {
            "next_stop_eta": eta_text(estimate.stops_s[0], live=True),
            "end_eta": eta_text(estimate.eta_s, live=True),
        }
    return facts


def _planned(mission: MissionFacts) -> dict[str, object]:
    """A planned mission the model can start by ID. Its time shows on the card."""
    facts: dict[str, object] = {"stops": len(mission.stops)}
    if mission.id:
        facts["id"] = mission.id
    if mission.name:
        facts["name"] = mission.name
    return facts


def _points(snapshot: Snapshot) -> dict[str, Point]:
    """Every place the model may name now: the catalog, and map-pin with a clicked point."""
    points = {key: Point(place.lat, place.lon) for key, place in PLACES.items()}
    if snapshot.map_pin is not None:
        points[MAP_PIN] = snapshot.map_pin
    return points


def _to_places(drone: Drone, snapshot: Snapshot) -> dict[str, dict[str, object]]:
    """Distance and time from where the drone is now, as a flight there would go."""
    flight = drone.flight
    if flight is None:
        return {}
    facts: dict[str, dict[str, object]] = {}
    for place_id, point in _points(snapshot).items():
        estimate = place_estimate(drone, (place_id,), snapshot.map_pin)
        if estimate.eta_s is None:
            return {}
        facts[place_id] = {
            "distance_m": _meters(distance_m(flight.position, point)),
            "eta": eta_text(estimate.eta_s),
        }
    return facts


def _drone(drone: Drone, snapshot: Snapshot) -> dict[str, object]:
    facts: dict[str, object] = {
        "id": drone.id,
        # The stored name is untrusted text: the model gets the number only.
        "name": f"Sandbox drone {int(drone.id[-3:])}",
        "state": drone.state,
    }
    if (flight := drone.flight) is not None:
        # Without a link the numbers are the last ones received: say so, drop the instant speed.
        live = drone.state.get("link") == "UP"
        if not live:
            facts["last_known"] = True
        position: dict[str, object] = {
            "lat": round(flight.position.lat, 5),
            "lon": round(flight.position.lon, 5),
            "altitude_m": round_half_up(flight.altitude_m),
        }
        if live and flight.ground_speed_mps is not None:
            position["ground_speed_mps"] = round(flight.ground_speed_mps, 1)
        if place := _place_at(flight.position, flight.home):
            position["at"] = place
        facts["position"] = position
        facts["cruise_mps"] = flight.cruise_mps
        if flight.est_remaining_s is not None:
            facts["battery_minutes_left"] = flight.est_remaining_s // 60
        if target := _target(drone):
            facts["target"] = target
    missions = snapshot.missions.get(drone.id)
    if missions and missions.active:
        facts["active_mission"] = _active_mission(drone, missions.active)
    if missions and missions.planned:
        facts["planned_missions"] = [_planned(mission) for mission in missions.planned]
        if missions.more_planned:
            facts["more_planned_missions"] = True
    if to_places := _to_places(drone, snapshot):
        facts["to_places"] = to_places
    return facts


def _closest(snapshot: Snapshot, place: Point) -> str | None:
    known = [
        (distance_m(drone.flight.position, place), drone.id)
        for drone in snapshot.drones
        if drone.flight is not None and drone.state.get("link") == "UP"
    ]
    return min(known)[1] if known else None


def _catalog_entry(place_id: str, place: Place) -> dict[str, object]:
    """Names in English and Hebrew, so the model matches a place in either language."""
    entry: dict[str, object] = {"id": place_id, "name": place.name}
    if place.hebrew:
        entry["name_he"] = place.hebrew[0]
    if aliases := (*place.aliases, *place.hebrew[1:]):
        entry["aliases"] = aliases
    return entry


# The model sees the clicked point by this entry only, never by its coordinates (ADR 0025).
PIN_ENTRY: dict[str, object] = {
    "id": MAP_PIN,
    "name": "The point the user picked on the map",
    "aliases": ("here", "there", "this point", "the pin", "כאן", "לכאן", "הנקודה"),
}


def model_context(snapshot: Snapshot) -> dict[str, object]:
    entries = {key: _catalog_entry(key, place) for key, place in PLACES.items()}
    if snapshot.map_pin is not None:
        entries[MAP_PIN] = dict(PIN_ENTRY)
    places = []
    for place_id, point in _points(snapshot).items():
        entry = entries[place_id]
        if closest := _closest(snapshot, point):
            entry["closest_drone"] = closest
        places.append(entry)
    return {
        "drones": [_drone(drone, snapshot) for drone in snapshot.drones],
        "recent_alerts": snapshot.recent_alerts,
        "alerts_truncated": snapshot.alerts_truncated,
        "places": places,
    }
