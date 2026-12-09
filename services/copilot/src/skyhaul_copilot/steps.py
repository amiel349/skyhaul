"""Plan concrete fleet operations from checked intents and current sandbox state."""

from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

import httpx
from skyhaul_contracts.eta import NO_ESTIMATE, Estimate, Point, Trip, estimate

from skyhaul_copilot.access import fleet_get, unavailable
from skyhaul_copilot.places import PLACES
from skyhaul_copilot.snapshot import Drone, Snapshot

Operation = Literal[
    "goto", "return_home", "land", "create_mission", "create_and_start_mission", "abort_return_home"
]
ALTITUDE_M = 40.0  # Same height as the sandbox's patrols.
AIRBORNE = ("TAKING_OFF", "HOVERING", "FLYING", "RETURNING", "LANDING")
MISSIONS = ("create_mission", "create_and_start_mission")


class PlanUnavailable(Exception):
    """A current drone state does not support a requested operation."""


class ConflictingIntents(PlanUnavailable):
    """Two movement intents depend on future state for the same drone."""


@dataclass(frozen=True)
class Step:
    operation: Operation
    drone_id: str
    description: str
    place_ids: tuple[str, ...] = ()
    mission_id: UUID | None = None
    arms_drone: bool = False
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
            "waypoints": [waypoint(place_id) for place_id in self.place_ids],
            "mission_id": str(self.mission_id) if self.mission_id else None,
            "arms_drone": self.arms_drone,
        }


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


def place_estimate(drone: Drone, place_ids: tuple[str, ...]) -> Estimate:
    points = tuple(Point(PLACES[place].lat, PLACES[place].lon) for place in place_ids)
    return drone_estimate(drone, points, lands_at_end=False)


def _home(drone: Drone) -> Estimate:
    if drone.flight is None:
        return NO_ESTIMATE
    return drone_estimate(drone, (drone.flight.home,), lands_at_end=True)


def waypoint(place_id: str) -> dict[str, float]:
    place = PLACES[place_id]
    return {"lat": place.lat, "lon": place.lon, "altitude_m": ALTITUDE_M}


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


def _fly(drone: Drone, place_id: str, mission: UUID | None) -> tuple[Step, ...]:
    destination = PLACES[place_id].name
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
                eta=place_estimate(drone, (place_id,)),
            ),
        )
    if state in ("LANDED", "ARMED"):
        arm = state == "LANDED"
        verb = "Arm and launch" if arm else "Launch"
        return (
            Step(
                "create_and_start_mission",
                drone.id,
                f"{verb} {label} on a one-stop mission to {destination} at {ALTITUDE_M:g} m.",
                (place_id,),
                arms_drone=arm,
                eta=place_estimate(drone, (place_id,)),
            ),
        )
    if state in AIRBORNE:
        return (
            Step(
                "goto",
                drone.id,
                f"Fly {label} to {destination} at {ALTITUDE_M:g} m.",
                (place_id,),
                eta=place_estimate(drone, (place_id,)),
            ),
        )
    raise PlanUnavailable


def plan(
    fleet: httpx.Client, snapshot: Snapshot, actions: list[dict[str, Any]]
) -> tuple[Step, ...]:
    drones = {drone.id: drone for drone in snapshot.drones}
    moving = [action["drone_id"] for action in actions if action["type"] != "plan_mission"]
    if len(set(moving)) != len(moving):
        raise ConflictingIntents
    steps: list[Step] = []
    for action in actions:
        drone = drones.get(action["drone_id"])
        if drone is None:
            raise PlanUnavailable
        kind = action["type"]
        if kind == "plan_mission":
            places = tuple(action["place_ids"])
            destinations = ", ".join(PLACES[place].name for place in places)
            steps.append(
                Step(
                    "create_mission",
                    drone.id,
                    f"Plan a mission for {drone.name} at {ALTITUDE_M:g} m: {destinations}.",
                    places,
                    eta=place_estimate(drone, places),
                )
            )
            continue
        mission = _mission(fleet, drone.id)
        if kind == "fly_to":
            steps.extend(_fly(drone, action["place_id"], mission))
        elif kind in ("return_home", "land") and drone.state.get("flight_state") in AIRBORNE:
            text = (
                f"Return {drone.name} home and land."
                if kind == "return_home"
                else f"Land {drone.name} in place."
            )
            if mission:
                text += " This ends its patrol."
            eta = _home(drone) if kind == "return_home" else NO_ESTIMATE
            steps.append(Step(kind, drone.id, text, mission_id=mission, eta=eta))
        else:
            raise PlanUnavailable
    return tuple(steps)
