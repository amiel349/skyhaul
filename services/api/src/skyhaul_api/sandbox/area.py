"""Where sandbox drones live: the demo area (``contracts/geo/demo-area.v1.json``), random start
points inside it, patrol waypoints that stay inside it, and new namespaces.

The area file is the one source of truth (the seed script and the map read it too). In the
repository it is found by walking up from this module; the API image copies it to
``/app/contracts/geo``, which the same walk finds from the installed package.
"""

from __future__ import annotations

import json
import math
import random
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from skyhaul_fleet_core.namespaces import SANDBOX_PREFIX

AREA_FILE: Final = Path("contracts/geo/demo-area.v1.json")
# RFC 4648 base32, lowercase: the contract's SandboxNamespace is sb[a-z2-7]{10}.
BASE32: Final = "abcdefghijklmnopqrstuvwxyz234567"
NAMESPACE_CHARS: Final = 10
M_PER_DEG: Final = 111_320.0
COORD_DIGITS: Final = 6
PATROL_RADIUS_M: Final = 250.0
PATROL_POINTS: Final = 12
PATROL_ALTITUDE_M: Final = 40.0


@dataclass(frozen=True)
class DemoArea:
    lat_min: float
    lat_max: float
    lon_min: float
    lon_max: float

    def contains(self, point: dict[str, float]) -> bool:
        return (
            self.lat_min <= point["lat"] <= self.lat_max
            and self.lon_min <= point["lon"] <= self.lon_max
        )

    def clamp(self, lat: float, lon: float) -> dict[str, float]:
        return {
            "lat": round(min(max(lat, self.lat_min), self.lat_max), COORD_DIGITS),
            "lon": round(min(max(lon, self.lon_min), self.lon_max), COORD_DIGITS),
        }


def find_area_file(start: Path = Path(__file__)) -> Path | None:
    for parent in start.resolve().parents:
        candidate = parent / AREA_FILE
        if candidate.is_file():
            return candidate
    return None


def load_area(path: Path | None = None) -> DemoArea:
    """The demo area. Raises ``FileNotFoundError`` when the file cannot be found."""
    found = path or find_area_file()
    if found is None:
        raise FileNotFoundError(str(AREA_FILE))
    bounds: dict[str, Any] = json.loads(found.read_text())["bounds"]
    return DemoArea(
        float(bounds["lat_min"]),
        float(bounds["lat_max"]),
        float(bounds["lon_min"]),
        float(bounds["lon_max"]),
    )


def new_namespace() -> str:
    """``sb`` plus 10 random base32 characters: new for every simulation, never reused."""
    return SANDBOX_PREFIX + "".join(secrets.choice(BASE32) for _ in range(NAMESPACE_CHARS))


def random_positions(count: int, area: DemoArea, rng: random.Random) -> list[dict[str, float]]:
    """``count`` points uniformly inside the area (demo positions, not security relevant)."""
    return [
        area.clamp(rng.uniform(area.lat_min, area.lat_max), rng.uniform(area.lon_min, area.lon_max))
        for _ in range(count)
    ]


def patrol(home: dict[str, float], index: int, area: DemoArea) -> list[dict[str, float]]:
    """One lap of a circle around ``home``, every point clamped into the area."""
    lat0, lon0 = home["lat"], home["lon"]
    radius = PATROL_RADIUS_M + 50.0 * (index % 4)
    lon_scale = M_PER_DEG * math.cos(math.radians(lat0))
    waypoints = []
    for step in range(PATROL_POINTS):
        angle = math.radians(step * 360 / PATROL_POINTS + 30 * index)
        point = area.clamp(
            lat0 + radius * math.sin(angle) / M_PER_DEG,
            lon0 + radius * math.cos(angle) / lon_scale,
        )
        waypoints.append({**point, "altitude_m": PATROL_ALTITUDE_M})
    return waypoints


def drone_ids(namespace: str, count: int) -> list[str]:
    """The ids the simulator gives a fresh namespace's drones: ``<ns>-d001`` up."""
    return [f"{namespace}-d{number:03d}" for number in range(1, count + 1)]
