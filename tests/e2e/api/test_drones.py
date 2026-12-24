"""The fleet's drones, through the deployed API and its database."""

from __future__ import annotations

import pytest

from tests.client.models import Drone
from tests.infra.drones.factory import DroneFactory
from tests.infra.skyhaul import Databases, Skyhaul


class TestRegisteredDrone:
    """One drone for the whole class: registered once, removed when the class is done."""

    @pytest.fixture(scope="class")
    @classmethod
    def courier(cls, suite_drones: DroneFactory) -> Drone:
        return suite_drones.register(name="Suite courier")

    def test_registered_drone_is_served_to_a_viewer(self, skyhaul: Skyhaul, courier: Drone) -> None:
        served = skyhaul.viewer.api.drones.get(courier.id).data

        assert (served.name, served.home) == ("Suite courier", courier.home)

    def test_registered_drone_is_stored_in_the_database(
        self, skyhaul_db: Databases, courier: Drone
    ) -> None:
        row = skyhaul_db.postgres.drone(courier.id)

        assert row is not None
        assert (row.name, row.deleted) == ("Suite courier", False)
        assert courier.id.startswith(f"{row.namespace}-")
