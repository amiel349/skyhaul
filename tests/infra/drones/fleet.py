"""The fake drones of one namespace, and the radio they share."""

from __future__ import annotations

from collections.abc import Callable

from tests.infra.api.models import Drone
from tests.infra.drones.fake import FakeDrone
from tests.infra.drones.radio import DroneRadio

type MakeDrone = Callable[[Drone, DroneRadio], FakeDrone]


class FakeFleet:
    """Opens its radio (one broker connection, one thread) with its first drone, so a test
    without fake drones opens nothing."""

    def __init__(self, make_radio: Callable[[], DroneRadio], make_drone: MakeDrone) -> None:
        self._make_radio = make_radio
        self._make_drone = make_drone
        self._radio: DroneRadio | None = None
        self._closed = False

    def power_on(self, drone: Drone, battery_pct: float) -> FakeDrone:
        if self._closed:
            raise RuntimeError("this fleet is closed: its test or suite is over")
        if self._radio is None:
            radio = self._make_radio()
            radio.start()
            self._radio = radio
        fake = self._make_drone(drone, self._radio)
        fake.power_on(battery_pct=battery_pct)
        return fake

    def close(self) -> None:
        """Every fake drone goes silent. Raises if their radio failed at any time."""
        self._closed = True
        radio, self._radio = self._radio, None
        if radio is not None:
            radio.stop()
