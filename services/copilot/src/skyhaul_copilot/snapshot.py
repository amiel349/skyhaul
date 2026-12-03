"""Only selected fields about the caller's running sandbox leave Copilot."""

from dataclasses import dataclass

import httpx

from skyhaul_copilot.access import Owner, fleet_get, unavailable
from skyhaul_copilot.places import PLACES

STATE_FIELDS = ("flight_state", "armed", "link", "battery_pct")


@dataclass(frozen=True)
class Drone:
    id: str
    name: str
    state: dict[str, object]


@dataclass(frozen=True)
class Snapshot:
    drones: tuple[Drone, ...]
    recent_alerts: tuple[dict[str, str], ...]
    alerts_truncated: bool = False

    def model_data(self) -> dict[str, object]:
        return {
            "drones": [
                {"id": drone.id, "name": drone.name, "state": drone.state} for drone in self.drones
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
        clean = {
            key: state[key]
            for key in STATE_FIELDS
            if key in state and isinstance(state[key], (str, bool, int, float))
        }
    return Drone(expected_id, name, clean)


def load_snapshot(client: httpx.Client, owner: Owner, *, include_alerts: bool) -> Snapshot:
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
    if not include_alerts:
        return Snapshot(drones, ())
    page = fleet_get(client, "alerts", params={"limit": 100, "open": "true"})
    alerts = tuple(
        {
            key: str(row[key])
            for key in ("drone_id", "code", "severity", "message")
            if isinstance(row.get(key), str)
        }
        for row in _items(page)
        if row.get("drone_id") in owner.drone_ids
    )
    return Snapshot(drones, alerts[:25], len(alerts) > 25 or bool(page.get("next_cursor")))
