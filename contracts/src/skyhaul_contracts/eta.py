"""Time to destination: the formula of ``contracts/eta/README.md`` (ADR 0025).

Standard library only. The web has its own TypeScript copy; both run every case in
``contracts/eta/cases.json``, so change a rule there first.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

EARTH_RADIUS_M: Final = 6371008.8
CLIMB_MPS: Final = 3.0
DESCEND_MPS: Final = 2.0
BATTERY_WARNING_RATIO: Final = 0.8
DEFAULT_CRUISE_MPS: Final = 10.0
"""The simulator's cruise speed until a SET_SPEED is accepted."""

ON_GROUND: Final = frozenset({"LANDED", "ARMED"})


@dataclass(frozen=True)
class Point:
    lat: float
    lon: float


@dataclass(frozen=True)
class Trip:
    """The inputs of the README's table, one field each."""

    position: Point
    altitude_m: float
    flight_state: str
    link: str
    cruise_mps: float
    takeoff_altitude_m: float | None
    targets: tuple[Point, ...]
    lands_at_end: bool
    home: Point
    est_remaining_s: int | None


@dataclass(frozen=True)
class Estimate:
    eta_s: int | None
    stops_s: tuple[int, ...]
    battery_warning: bool


NO_ESTIMATE: Final = Estimate(None, (), False)


def distance_m(a: Point, b: Point) -> float:
    """Haversine great-circle distance."""
    phi1, phi2 = math.radians(a.lat), math.radians(b.lat)
    d_phi, d_lambda = phi2 - phi1, math.radians(b.lon - a.lon)
    h = math.sin(d_phi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(h)))


def round_half_up(seconds: float) -> int:
    """``floor(x + 0.5)``; Python's ``round`` is half-to-even."""
    return math.floor(seconds + 0.5)


def estimate(trip: Trip) -> Estimate:
    """Seconds to each target and to the end of the plan, and the battery warning.

    Raises ValueError for inputs the README rules out: a cruise speed that is not positive,
    or a ground start with targets but no takeoff altitude."""
    if trip.link == "LOST" or trip.flight_state == "LANDING" or not trip.targets:
        return NO_ESTIMATE
    if not trip.cruise_mps > 0:
        raise ValueError("cruise_mps must be positive")
    if trip.flight_state in ON_GROUND:
        if trip.takeoff_altitude_m is None:
            raise ValueError("a ground start needs takeoff_altitude_m")
        altitude = trip.takeoff_altitude_m
        t = altitude / CLIMB_MPS
    else:
        altitude, t = trip.altitude_m, 0.0
    stops: list[float] = []
    previous = trip.position
    for target in trip.targets:
        t += distance_m(previous, target) / trip.cruise_mps
        stops.append(t)
        previous = target
    descent = altitude / DESCEND_MPS
    if trip.lands_at_end:
        total, way_home = t + descent, 0.0
    else:
        total, way_home = t, distance_m(previous, trip.home) / trip.cruise_mps + descent
    warning = (
        trip.est_remaining_s is not None
        and total + way_home > BATTERY_WARNING_RATIO * trip.est_remaining_s
    )
    return Estimate(round_half_up(total), tuple(round_half_up(s) for s in stops), warning)
