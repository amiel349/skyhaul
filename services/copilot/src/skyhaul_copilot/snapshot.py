"""Only selected fields about the caller's running sandbox leave Copilot."""

import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from uuid import UUID

import httpx
from skyhaul_contracts.eta import DEFAULT_CRUISE_MPS, Point

from skyhaul_copilot.access import Owner, fleet_get, unavailable

MISSION_NAME_MAX = 40
PLANNED_LIMIT = 3

FLIGHT_STATES = ("LANDED", "ARMED", "TAKING_OFF", "HOVERING", "FLYING", "RETURNING", "LANDING")
ALERT_CODES = (
    "LOW_BATTERY",
    "CRITICAL_BATTERY",
    "GEOFENCE_BREACH",
    "LINK_RESTORED",
    "LINK_LOST",
    "MISSION_FAILED",
)
ALERT_SEVERITIES = ("INFO", "WARNING", "CRITICAL")
ALERT_PAGE = 20
RECENT_ALERTS_MAX = 25


@dataclass(frozen=True)
class Flight:
    """What the time to destination and the model's facts need. The home stays server-side."""

    position: Point
    altitude_m: float
    home: Point
    cruise_mps: float
    est_remaining_s: int | None
    target: Point | None = None
    ground_speed_mps: float | None = None


@dataclass(frozen=True)
class MissionFacts:
    """A mission as the model sees it. The name is the owner's own text: untrusted, bounded."""

    name: str | None
    stops: tuple[Point, ...]
    next_index: int = 0
    # The fleet API's mission ID, so start_mission and abort_mission can name it.
    id: str | None = None


@dataclass(frozen=True)
class DroneMissions:
    active: MissionFacts | None = None
    planned: tuple[MissionFacts, ...] = ()
    more_planned: bool = False


@dataclass(frozen=True)
class Drone:
    id: str
    name: str
    state: dict[str, object]
    flight: Flight | None = None


@dataclass(frozen=True)
class Snapshot:
    drones: tuple[Drone, ...]
    recent_alerts: tuple[dict[str, str], ...] = ()
    alerts_truncated: bool = False
    # Active and planned missions per drone ID, read only for the model (context.py).
    missions: Mapping[str, DroneMissions] = field(default_factory=dict)
    # The point the user clicked with Pick on map, checked inside the demo area. Only for the
    # message that carries it, and for confirming that message's proposal (ADR 0025).
    map_pin: Point | None = None


def _items(page: dict[str, object]) -> list[dict[str, object]]:
    rows = page.get("items")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise unavailable()
    return rows


def _drone(row: dict[str, object], expected_id: str) -> Drone:
    if row.get("id") != expected_id or not isinstance(name := row.get("name"), str):
        raise unavailable()
    state = row.get("state")
    clean: dict[str, object] = {}
    if isinstance(state, dict):
        if state.get("flight_state") in FLIGHT_STATES:
            clean["flight_state"] = state["flight_state"]
        if state.get("link") in ("UP", "LOST"):
            clean["link"] = state["link"]
        if isinstance(armed := state.get("armed"), bool):
            clean["armed"] = armed
        if (
            isinstance(battery := state.get("battery_pct"), (int, float))
            and not isinstance(battery, bool)
            and 0 <= battery <= 100
        ):
            clean["battery_pct"] = battery
    return Drone(expected_id, name, clean, _flight(row))


def _number(value: object, low: float, high: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and low <= value <= high else None


def _point(value: object) -> Point | None:
    if not isinstance(value, dict):
        return None
    lat, lon = _number(value.get("lat"), -90, 90), _number(value.get("lon"), -180, 180)
    return None if lat is None or lon is None or lon == 180 else Point(lat, lon)


def _flight(row: dict[str, object]) -> Flight | None:
    """The ETA inputs, or None when any of them is missing or out of range."""
    state = row.get("state")
    if not isinstance(state, dict) or not isinstance(position := state.get("position"), dict):
        return None
    where, home = _point(position), _point(row.get("home"))
    altitude = _number(position.get("altitude_m"), 0, 150)
    cruise = _number(state.get("cruise_mps", DEFAULT_CRUISE_MPS), 0.5, 20)
    remaining = state.get("est_remaining_s")
    if remaining is not None and (type(remaining) is not int or remaining < 0):
        return None
    if where is None or home is None or altitude is None or cruise is None:
        return None
    target = _point(state.get("target"))
    speed = _number(position.get("ground_speed_mps"), 0, 100)
    return Flight(where, altitude, home, cruise, remaining, target, speed)


def load_snapshot(client: httpx.Client, owner: Owner) -> Snapshot:
    rows = _items(fleet_get(client, "drones", params={"limit": 100}))
    scoped = {str(row.get("id")): row for row in rows if row.get("id") in owner.drone_ids}
    # An admin can also see staff drones. Fetch any owned drone beyond the first page by ID.
    drones = tuple(
        _drone(
            scoped[drone_id] if drone_id in scoped else fleet_get(client, f"drones/{drone_id}"),
            drone_id,
        )
        for drone_id in owner.drone_ids
    )
    return Snapshot(drones)


def with_recent_alerts(client: httpx.Client, snapshot: Snapshot) -> Snapshot:
    """The newest open alert of each code per drone, from its ALERT_PAGE newest open alerts.
    One per code: a drone's repeated MISSION_FAILED (which never clears by itself, #283)
    cannot push its LOW_BATTERY out of the sample. The sample stays bounded for staff admins:
    at most one row per code and drone, and RECENT_ALERTS_MAX in all."""
    alerts: list[tuple[str, dict[str, str]]] = []
    truncated = False
    for drone in snapshot.drones:
        page = fleet_get(
            client, "alerts", params={"limit": ALERT_PAGE, "open": "true", "drone_id": drone.id}
        )
        truncated |= bool(page.get("next_cursor"))
        seen: set[object] = set()
        for row in _items(page):  # newest first
            code, severity = row.get("code"), row.get("severity")
            if (
                row.get("drone_id") == drone.id
                and code in ALERT_CODES
                and severity in ALERT_SEVERITIES
                and code not in seen
            ):
                seen.add(code)
                alerts.append(
                    (
                        str(row.get("raised_at", "")),
                        {"drone_id": drone.id, "code": str(code), "severity": str(severity)},
                    )
                )
    recent = sorted(alerts, key=lambda alert: alert[0], reverse=True)
    return replace(
        snapshot,
        recent_alerts=tuple(alert for _, alert in recent[:RECENT_ALERTS_MAX]),
        alerts_truncated=truncated or len(recent) > RECENT_ALERTS_MAX,
    )


def mission_id(value: object) -> str | None:
    """A canonical lowercase UUID, the form the actions v2 schema accepts."""
    try:
        return str(UUID(value)) if isinstance(value, str) else None
    except ValueError:
        return None


def mission_stops(row: dict[str, object]) -> tuple[Point, ...] | None:
    waypoints = row.get("waypoints")
    if not isinstance(waypoints, list) or not waypoints:
        return None
    stops = [point for waypoint in waypoints if (point := _point(waypoint)) is not None]
    return tuple(stops) if len(stops) == len(waypoints) else None


def mission_name(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    printable = "".join(char if char.isprintable() else " " for char in value)
    name = " ".join(printable.split())[:MISSION_NAME_MAX]
    return name or None


def _mission(row: dict[str, object], drone_id: str, state: str) -> MissionFacts | None:
    if row.get("drone_id") != drone_id or row.get("state") != state:
        return None
    stops = mission_stops(row)
    if stops is None:
        return None
    index = row.get("waypoint_index")
    next_index = index if type(index) is int and 0 <= index < len(stops) else 0
    return MissionFacts(mission_name(row.get("name")), stops, next_index, mission_id(row.get("id")))


def with_missions(client: httpx.Client, snapshot: Snapshot) -> Snapshot:
    """The active mission and the first planned ones per drone. Odd rows are left out."""
    missions: dict[str, DroneMissions] = {}
    for drone in snapshot.drones:
        found: dict[str, list[MissionFacts]] = {}
        more = False
        for state, limit in (("ACTIVE", 1), ("PLANNED", PLANNED_LIMIT)):
            page = fleet_get(
                client, "missions", params={"drone_id": drone.id, "state": state, "limit": limit}
            )
            more |= state == "PLANNED" and bool(page.get("next_cursor"))
            rows = (_mission(row, drone.id, state) for row in _items(page))
            found[state] = [mission for mission in rows if mission is not None]
        active = found["ACTIVE"][0] if found["ACTIVE"] else None
        missions[drone.id] = DroneMissions(active, tuple(found["PLANNED"]), more)
    return replace(snapshot, missions=missions)
