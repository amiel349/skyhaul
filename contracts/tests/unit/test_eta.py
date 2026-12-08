"""The Python ETA function against the shared vectors (contracts/eta/cases.json), plus the edge
rules of contracts/eta/README.md that no vector pins."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from skyhaul_contracts import eta

VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "eta" / "cases.json").read_text(encoding="utf-8")
)
TOLERANCE_S = VECTORS["constants"]["tolerance_s"]
HOME = eta.Point(32.06, 34.8)
HERE = eta.Point(32.07, 34.79)
# About 8 m north of HERE: 0.4 s at 20 m/s.
STEP_NORTH = 7.2e-5


def _point(data: dict[str, float]) -> eta.Point:
    return eta.Point(data["lat"], data["lon"])


def _trip(given: dict[str, Any]) -> eta.Trip:
    return eta.Trip(
        position=_point(given["position"]),
        altitude_m=given["altitude_m"],
        flight_state=given["flight_state"],
        link=given["link"],
        cruise_mps=given["cruise_mps"],
        takeoff_altitude_m=given["takeoff_altitude_m"],
        targets=tuple(_point(target) for target in given["targets"]),
        lands_at_end=given["lands_at_end"],
        home=_point(given["home"]),
        est_remaining_s=given["est_remaining_s"],
    )


def _close(actual: int | None, expected: int | None) -> bool:
    if actual is None or expected is None:
        return actual is expected
    return abs(actual - expected) <= TOLERANCE_S


def flying(*targets: eta.Point, **changes: Any) -> eta.Trip:
    trip = eta.Trip(HERE, 40.0, "FLYING", "UP", 10.0, None, targets, False, HOME, None)
    return replace(trip, **changes)


@pytest.mark.parametrize("case", VECTORS["cases"], ids=lambda case: case["name"])
def test_every_shared_vector_passes(case: dict[str, Any]) -> None:
    expected = case["expected"]

    result = eta.estimate(_trip(case["input"]))

    assert _close(result.eta_s, expected["eta_s"])
    assert len(result.stops_s) == len(expected["stops_s"])
    assert all(_close(a, e) for a, e in zip(result.stops_s, expected["stops_s"], strict=True))
    assert result.battery_warning is expected["battery_warning"]


def test_constants_match_the_vector_file() -> None:
    constants = VECTORS["constants"]

    assert (
        constants["earth_radius_m"],
        constants["climb_mps"],
        constants["descend_mps"],
        constants["battery_warning_ratio"],
    ) == (eta.EARTH_RADIUS_M, eta.CLIMB_MPS, eta.DESCEND_MPS, eta.BATTERY_WARNING_RATIO)


def test_half_seconds_round_up_not_to_even() -> None:
    # Zero distance, then a 5 m descent at 2 m/s: 2.5 s, which round() would make 2.
    trip = flying(HERE, altitude_m=5.0, lands_at_end=True)

    assert eta.estimate(trip).eta_s == 3


def test_rounding_happens_once_at_the_end_not_per_leg() -> None:
    # Two legs of about 0.4 s: rounded per leg they would sum to 0.
    first = eta.Point(HERE.lat + STEP_NORTH, HERE.lon)
    second = eta.Point(HERE.lat + 2 * STEP_NORTH, HERE.lon)

    result = eta.estimate(flying(first, second, cruise_mps=20.0))

    assert (result.stops_s, result.eta_s) == ((0, 1), 1)


def test_taking_off_counts_as_airborne_with_no_climb() -> None:
    trip = flying(HERE, flight_state="TAKING_OFF", altitude_m=12.0, takeoff_altitude_m=40.0)

    assert eta.estimate(trip).eta_s == 0


def test_armed_start_adds_the_climb_to_the_takeoff_altitude() -> None:
    trip = flying(HERE, flight_state="ARMED", altitude_m=0.0, takeoff_altitude_m=30.0)

    assert eta.estimate(trip).eta_s == 10


def test_a_ground_start_without_a_takeoff_altitude_is_refused() -> None:
    with pytest.raises(ValueError, match="takeoff_altitude_m"):
        eta.estimate(flying(HOME, flight_state="LANDED"))


def test_a_cruise_speed_that_is_not_positive_is_refused() -> None:
    with pytest.raises(ValueError, match="cruise_mps"):
        eta.estimate(flying(HOME, cruise_mps=0.0))


def test_no_estimate_skips_the_input_checks() -> None:
    # Link lost: nothing is computed, so a missing takeoff altitude does not matter.
    trip = flying(HOME, flight_state="LANDED", link="LOST")

    assert eta.estimate(trip) == eta.NO_ESTIMATE


def test_the_way_home_counts_toward_the_battery_warning() -> None:
    # The stop is here, so the trip itself is 0 s; the way home is over 100 s.
    trip = flying(HERE, est_remaining_s=100)

    assert eta.estimate(trip).battery_warning is True
