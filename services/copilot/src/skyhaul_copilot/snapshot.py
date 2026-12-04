"""Only selected fields about the caller's running sandbox leave Copilot."""

from dataclasses import dataclass

import httpx

from skyhaul_copilot.access import Owner, fleet_get, unavailable
from skyhaul_copilot.places import PLACES

FLIGHT_STATES = ("LANDED", "ARMED", "TAKING_OFF", "HOVERING", "FLYING", "RETURNING", "LANDING")
ALERT_CODES = ("LOW_BATTERY", "CRITICAL_BATTERY", "GEOFENCE_BREACH", "LINK_RESTORED", "LINK_LOST")
ALERT_SEVERITIES = ("INFO", "WARNING", "CRITICAL")


@dataclass(frozen=True)
class Drone:
    id: str
    name: str
    state: dict[str, object]


@dataclass(frozen=True)
class Snapshot:
    drones: tuple[Drone, ...]
    recent_alerts: tuple[dict[str, str], ...] = ()
    alerts_truncated: bool = False

    def model_data(self) -> dict[str, object]:
        return {
            "drones": [
                {
                    "id": drone.id,
                    "name": f"Sandbox drone {int(drone.id[-3:])}",
                    "state": drone.state,
                }
                for drone in self.drones
            ],
            "recent_alerts": self.recent_alerts,
            "alerts_truncated": self.alerts_truncated,
            "places": [
                {"id": place_id, "name": place.name, "aliases": place.aliases}
                for place_id, place in PLACES.items()
            ],
        }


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
    return Drone(expected_id, name, clean)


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
    # Three open alerts per sandbox drone keeps the sample bounded even for staff admins.
    alerts: list[tuple[str, dict[str, str]]] = []
    truncated = False
    for drone in snapshot.drones:
        page = fleet_get(
            client, "alerts", params={"limit": 3, "open": "true", "drone_id": drone.id}
        )
        truncated |= bool(page.get("next_cursor"))
        for row in _items(page):
            code, severity = row.get("code"), row.get("severity")
            if (
                row.get("drone_id") == drone.id
                and code in ALERT_CODES
                and severity in ALERT_SEVERITIES
            ):
                alerts.append(
                    (
                        str(row.get("raised_at", "")),
                        {"drone_id": drone.id, "code": str(code), "severity": str(severity)},
                    )
                )
    recent = sorted(alerts, key=lambda alert: alert[0], reverse=True)
    return Snapshot(
        snapshot.drones, tuple(alert for _, alert in recent[:25]), truncated or len(recent) > 25
    )
