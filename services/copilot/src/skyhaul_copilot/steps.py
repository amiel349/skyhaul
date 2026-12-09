"""Plan concrete fleet operations from checked intents and current sandbox state."""

from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Literal
from uuid import UUID

import httpx
from skyhaul_contracts.eta import NO_ESTIMATE, Estimate, Point, Trip, estimate

from skyhaul_copilot.access import fleet_find, fleet_get, unavailable
from skyhaul_copilot.places import MAP_PIN, MAP_PIN_NAME, PLACES
from skyhaul_copilot.snapshot import Drone, Snapshot, mission_name, mission_stops

Operation = Literal[
    "goto",
    "return_home",
    "land",
    "create_mission",
    "create_and_start_mission",
    "abort_return_home",
    "takeoff",
    "set_speed",
    "start_mission",
]
ALTITUDE_M = 40.0  # Same height as the sandbox's patrols.
AIRBORNE = ("TAKING_OFF", "HOVERING", "FLYING", "RETURNING", "LANDING")
ON_GROUND = ("LANDED", "ARMED")
# A planned mission may start from the ground (the fleet API arms a LANDED drone first) or
# from a steady flight. Not while the drone takes off, returns or lands.
START_STATES = ("LANDED", "ARMED", "HOVERING", "FLYING")
MISSIONS = ("create_mission", "create_and_start_mission", "start_mission")
MISSION_ACTIONS = ("start_mission", "abort_mission")
# Not movements: a drone may get one of each next to its one movement.
NOT_MOVEMENTS = ("plan_mission", "set_speed")


class PlanUnavailable(Exception):
    """A current drone state does not support a requested operation."""


class ConflictingIntents(PlanUnavailable):
    """Two movement intents depend on future state for the same drone."""


class UnknownMission(PlanUnavailable):
    """The mission is missing, removed, or not one of this sandbox's drones."""


@dataclass(frozen=True)
class Step:
    operation: Operation
    drone_id: str
    description: str
    place_ids: tuple[str, ...] = ()
    mission_id: UUID | None = None
    arms_drone: bool = False
    speed_mps: float | None = None
    # The clicked point, for a step that flies to map-pin. Part of identity() via waypoints.
    map_pin: Point | None = None
    # An estimate of the moment, so not part of identity(): the drone moves before confirm.
    eta: Estimate = NO_ESTIMATE

    def card(self) -> dict[str, str]:
        return {
            "operation": self.operation,
            "drone_id": self.drone_id,
            "description": self.description,
        }

    def display(self) -> dict[str, object]:
        """The proposal card: card() plus the time to destination when there is one."""
        if self.eta.eta_s is None:
            return {**self.card()}
        stops = {"stop_eta_s": list(self.eta.stops_s)} if self.operation in MISSIONS else {}
        return {**self.card(), "eta_s": self.eta.eta_s, **stops}

    def identity(self) -> dict[str, object]:
        """Durable comparison data. The card alone cannot detect a different patrol or place."""
        return {
            **self.card(),
            "waypoints": [waypoint(place_id, self.map_pin) for place_id in self.place_ids],
            "mission_id": str(self.mission_id) if self.mission_id else None,
            "arms_drone": self.arms_drone,
            "speed_mps": self.speed_mps,
        }


@dataclass(frozen=True)
class MissionRow:
    """A mission an action names by ID, read again from the fleet API on every plan."""

    id: UUID
    drone_id: str
    state: str
    name: str | None
    stops: tuple[Point, ...]


def drone_estimate(drone: Drone, targets: tuple[Point, ...], *, lands_at_end: bool) -> Estimate:
    flight, state, link = drone.flight, drone.state.get("flight_state"), drone.state.get("link")
    if flight is None or not isinstance(state, str) or not isinstance(link, str):
        return NO_ESTIMATE
    trip = Trip(
        position=flight.position,
        altitude_m=flight.altitude_m,
        flight_state=state,
        link=link,
        cruise_mps=flight.cruise_mps,
        # Copilot's launches and missions climb to the waypoint height.
        takeoff_altitude_m=None if state in AIRBORNE else ALTITUDE_M,
        targets=targets,
        lands_at_end=lands_at_end,
        home=flight.home,
        est_remaining_s=flight.est_remaining_s,
    )
    return estimate(trip)


def place_point(place_id: str, map_pin: Point | None) -> Point:
    """A catalog place, or the clicked point for map-pin. The model never supplies a point."""
    if place_id == MAP_PIN:
        if map_pin is None:
            raise PlanUnavailable
        return map_pin
    place = PLACES[place_id]
    return Point(place.lat, place.lon)


def place_name(place_id: str, map_pin: Point | None) -> str:
    """How the card names a destination. The pin shows its coordinates, rounded to ~10 m."""
    if place_id == MAP_PIN:
        point = place_point(place_id, map_pin)
        return f"{MAP_PIN_NAME} ({point.lat:.4f}, {point.lon:.4f})"
    return PLACES[place_id].name


def place_estimate(
    drone: Drone, place_ids: tuple[str, ...], map_pin: Point | None = None
) -> Estimate:
    points = tuple(place_point(place, map_pin) for place in place_ids)
    return drone_estimate(drone, points, lands_at_end=False)


def _home(drone: Drone) -> Estimate:
    if drone.flight is None:
        return NO_ESTIMATE
    return drone_estimate(drone, (drone.flight.home,), lands_at_end=True)


def waypoint(place_id: str, map_pin: Point | None = None) -> dict[str, float]:
    point = place_point(place_id, map_pin)
    return {"lat": point.lat, "lon": point.lon, "altitude_m": ALTITUDE_M}


def _mission(fleet: httpx.Client, drone_id: str) -> UUID | None:
    # DISPATCHING can advance to ACTIVE between reads. Check in that order so the
    # transition cannot hide a live mission between the two queries.
    for state in ("DISPATCHING", "ACTIVE"):
        page = fleet_get(
            fleet, "missions", params={"drone_id": drone_id, "state": state, "limit": 1}
        )
        if not isinstance(rows := page.get("items"), list):
            raise unavailable()
        if rows:
            row = rows[0]
            if (
                not isinstance(row, dict)
                or row.get("drone_id") != drone_id
                or row.get("state") != state
            ):
                raise unavailable()
            try:
                return UUID(row["id"])
            except (KeyError, ValueError, TypeError, AttributeError):
                raise unavailable() from None
    return None


def _named_mission(fleet: httpx.Client, drones: dict[str, Drone], mission_id: str) -> MissionRow:
    """The mission by ID. The fleet API scopes the read to the caller; the drone check keeps
    it to this sandbox, since an admin can also read staff missions."""
    try:
        wanted = UUID(mission_id)
    except ValueError:
        raise UnknownMission from None
    row = fleet_find(fleet, f"missions/{wanted}")
    if row is None:
        raise UnknownMission
    drone_id, state = row.get("drone_id"), row.get("state")
    if row.get("id") != str(wanted) or not isinstance(state, str):
        raise unavailable()
    if not isinstance(drone_id, str) or drone_id not in drones:
        raise UnknownMission
    stops = mission_stops(row)
    if stops is None:
        raise unavailable()
    return MissionRow(wanted, drone_id, state, mission_name(row.get("name")), stops)


def _fly(
    drone: Drone, place_id: str, mission: UUID | None, map_pin: Point | None
) -> tuple[Step, ...]:
    destination = place_name(place_id, map_pin)
    pin = map_pin if place_id == MAP_PIN else None
    eta = place_estimate(drone, (place_id,), map_pin)
    state = drone.state.get("flight_state")
    label = drone.name
    if mission:
        if state not in AIRBORNE:
            raise PlanUnavailable
        return (
            Step(
                "abort_return_home",
                drone.id,
                f"End the patrol for {label} and turn toward home.",
                mission_id=mission,
            ),
            Step(
                "goto",
                drone.id,
                f"Fly {label} to {destination} at {ALTITUDE_M:g} m.",
                (place_id,),
                map_pin=pin,
                eta=eta,
            ),
        )
    if state in ON_GROUND:
        arm = state == "LANDED"
        verb = "Arm and launch" if arm else "Launch"
        return (
            Step(
                "create_and_start_mission",
                drone.id,
                f"{verb} {label} on a one-stop mission to {destination} at {ALTITUDE_M:g} m.",
                (place_id,),
                arms_drone=arm,
                map_pin=pin,
                eta=eta,
            ),
        )
    if state in AIRBORNE:
        return (
            Step(
                "goto",
                drone.id,
                f"Fly {label} to {destination} at {ALTITUDE_M:g} m.",
                (place_id,),
                map_pin=pin,
                eta=eta,
            ),
        )
    raise PlanUnavailable


def _takeoff(drone: Drone, mission: UUID | None) -> Step:
    """TAKEOFF needs an ARMED drone (the simulator NACKs anything else). For a LANDED drone the
    step sends ARM first, as a mission launch does, so "take off" works from the ground."""
    state = drone.state.get("flight_state")
    if state not in ON_GROUND or mission:
        raise PlanUnavailable
    arm = state == "LANDED"
    verb = "Arm and take off" if arm else "Take off"
    return Step(
        "takeoff",
        drone.id,
        f"{verb} {drone.name} and hover at {ALTITUDE_M:g} m.",
        arms_drone=arm,
    )


def _start(drone: Drone, row: MissionRow, live: UUID | None) -> Step:
    state = drone.state.get("flight_state")
    if row.state != "PLANNED" or live or state not in START_STATES:
        raise PlanUnavailable
    arm = state == "LANDED"
    verb = "Arm and launch" if arm else "Launch"
    # The owner's own mission name, cleaned and bounded, shown as plain text.
    named = f' "{row.name}"' if row.name else ""
    stops = "1 stop" if len(row.stops) == 1 else f"{len(row.stops)} stops"
    return Step(
        "start_mission",
        drone.id,
        f"{verb} {drone.name} on its planned mission{named} ({stops}).",
        mission_id=row.id,
        arms_drone=arm,
        eta=drone_estimate(drone, row.stops, lands_at_end=False),
    )


def _abort(drone: Drone, row: MissionRow) -> Step:
    """Abort with RETURN_HOME, the same operation that ends a patrol before a new flight."""
    live = row.state in ("DISPATCHING", "ACTIVE")
    if not live or drone.state.get("flight_state") not in AIRBORNE:
        raise PlanUnavailable
    return Step(
        "abort_return_home",
        drone.id,
        f"End the mission of {drone.name}, return home and land.",
        mission_id=row.id,
        eta=_home(drone),
    )


def _set_speed(drone: Drone, speed: float) -> Step:
    if drone.state.get("flight_state") is None:
        raise PlanUnavailable
    return Step(
        "set_speed",
        drone.id,
        f"Set the cruise speed of {drone.name} to {speed:g} m/s.",
        speed_mps=speed,
    )


def _check_conflicts(targets: list[tuple[str, str]]) -> None:
    """One movement and one speed change per drone. Plans are not limited."""
    movements = Counter(drone for kind, drone in targets if kind not in NOT_MOVEMENTS)
    speeds = Counter(drone for kind, drone in targets if kind == "set_speed")
    if any(count > 1 for count in (*movements.values(), *speeds.values())):
        raise ConflictingIntents


def _at_speed(drone: Drone, speed: float | None) -> Drone:
    """The drone as its movement will fly: after the speed change proposed with it."""
    if speed is None or drone.flight is None:
        return drone
    return replace(drone, flight=replace(drone.flight, cruise_mps=speed))


def plan(
    fleet: httpx.Client, snapshot: Snapshot, actions: list[dict[str, Any]]
) -> tuple[Step, ...]:
    drones = {drone.id: drone for drone in snapshot.drones}
    named = {
        action["mission_id"]: _named_mission(fleet, drones, action["mission_id"])
        for action in actions
        if action["type"] in MISSION_ACTIONS
    }
    targets = [
        (
            action["type"],
            named[action["mission_id"]].drone_id
            if action["type"] in MISSION_ACTIONS
            else action["drone_id"],
        )
        for action in actions
    ]
    _check_conflicts(targets)
    speeds = {
        action["drone_id"]: float(action["speed_mps"])
        for action in actions
        if action["type"] == "set_speed"
    }
    # A speed change goes first, so the drone's movement flies at the new speed.
    ordered = sorted(
        zip(actions, targets, strict=True), key=lambda item: item[0]["type"] != "set_speed"
    )
    steps: list[Step] = []
    for action, (kind, drone_id) in ordered:
        found = drones.get(drone_id)
        if found is None:
            raise PlanUnavailable
        drone = _at_speed(found, speeds.get(drone_id))
        if kind == "set_speed":
            steps.append(_set_speed(found, speeds[drone_id]))
        elif kind == "plan_mission":
            places = tuple(action["place_ids"])
            destinations = ", ".join(place_name(place, snapshot.map_pin) for place in places)
            steps.append(
                Step(
                    "create_mission",
                    drone.id,
                    f"Plan a mission for {drone.name} at {ALTITUDE_M:g} m: {destinations}.",
                    places,
                    map_pin=snapshot.map_pin if MAP_PIN in places else None,
                    eta=place_estimate(drone, places, snapshot.map_pin),
                )
            )
        elif kind == "abort_mission":
            steps.append(_abort(drone, named[action["mission_id"]]))
        else:
            steps.extend(_movement(fleet, drone, action, named, snapshot.map_pin))
    return tuple(steps)


def _movement(
    fleet: httpx.Client,
    drone: Drone,
    action: dict[str, Any],
    named: dict[str, MissionRow],
    map_pin: Point | None,
) -> tuple[Step, ...]:
    kind = action["type"]
    mission = _mission(fleet, drone.id)
    if kind == "fly_to":
        return _fly(drone, action["place_id"], mission, map_pin)
    if kind == "takeoff":
        return (_takeoff(drone, mission),)
    if kind == "start_mission":
        return (_start(drone, named[action["mission_id"]], mission),)
    if kind in ("return_home", "land") and drone.state.get("flight_state") in AIRBORNE:
        text = (
            f"Return {drone.name} home and land."
            if kind == "return_home"
            else f"Land {drone.name} in place."
        )
        if mission:
            text += " This ends its patrol."
        eta = _home(drone) if kind == "return_home" else NO_ESTIMATE
        return (Step(kind, drone.id, text, mission_id=mission, eta=eta),)
    raise PlanUnavailable
