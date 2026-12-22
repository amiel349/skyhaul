"""The ``drone:{id}`` reader: the cruise speed for the time to destination (ADR 0025)."""

from skyhaul_fleet_core.live_state import read_live_state


def test_cruise_speed_is_the_stored_set_speed() -> None:
    state = read_live_state({b"flight_state": b'"FLYING"', b"cruise_mps": b"7.5"})

    assert state is not None
    assert state["cruise_mps"] == 7.5


def test_cruise_speed_defaults_to_the_simulator_speed_before_any_set_speed() -> None:
    state = read_live_state({b"flight_state": b'"FLYING"'})

    assert state is not None
    assert state["cruise_mps"] == 10.0
