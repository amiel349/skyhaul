"""The link-loss detector on a fake clock (#28): one LINK_LOST after 5 s of silence, one
clear on the next heartbeat, only drones that sent a heartbeat are watched."""

from __future__ import annotations

from skyhaul_fleet_core.clock import FakeClock
from skyhaul_ingestor.watchdog import LinkDetector


def after(clock: FakeClock, seconds: float) -> float:
    clock.advance(seconds)
    return clock.monotonic()


def test_five_seconds_of_silence_is_one_loss_and_the_next_heartbeat_one_clear() -> None:
    clock = FakeClock()
    detector = LinkDetector(after_s=5)
    detector.heard(["a-d001", "a-d002"], clock.monotonic())

    assert detector.silent(after(clock, 4.9)) == []
    detector.heard(["a-d002"], clock.monotonic())  # d002 keeps talking
    assert detector.silent(after(clock, 0.1)) == ["a-d001"]
    detector.mark_lost("a-d001")
    assert detector.silent(after(clock, 10)) == ["a-d002"]  # d001 is not raised twice
    detector.mark_lost("a-d002")
    assert detector.silent(after(clock, 10)) == []

    detector.heard(["a-d001"], clock.monotonic())
    assert detector.returned() == ["a-d001"]
    detector.mark_up("a-d001")
    assert detector.returned() == []
    # Watched again from its new heartbeat.
    assert detector.silent(after(clock, 5)) == ["a-d001"]


def test_unheard_drones_are_not_watched_and_a_seeded_loss_clears_on_heartbeat() -> None:
    clock = FakeClock()
    detector = LinkDetector(after_s=5)
    detector.seed_lost(["a-d003"])  # open LINK_LOST from before a restart
    assert detector.silent(after(clock, 60)) == []
    detector.heard(["a-d003"], clock.monotonic())
    assert detector.returned() == ["a-d003"]
