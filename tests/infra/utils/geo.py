"""Distances between positions, on a flat earth: exact enough over the demo area."""

from __future__ import annotations

import math
from typing import Final

from tests.infra.api.models import GeoPoint

METRES_PER_DEGREE: Final = 111_320.0


def distance_m(a: GeoPoint, b: GeoPoint) -> float:
    north = (b.lat - a.lat) * METRES_PER_DEGREE
    east = (b.lon - a.lon) * METRES_PER_DEGREE * math.cos(math.radians(a.lat))
    return math.hypot(north, east)
