"""A viewer watches the fleet and is offered no action on it.

That the server refuses a viewer's actions is the API's job, and each control's own rule has
a component test. These prove the wiring: a real viewer session gets the read-only page.
Every absence is checked after the thing it would sit on is shown, and the dispatcher
journeys use the same locators to find these controls."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from playwright.sync_api import expect

from tests.infra.api.models import Alert, Drone
from tests.infra.drones.factory import DroneFactory
from tests.infra.skyhaul import Skyhaul


@dataclass(frozen=True)
class Stranded:
    drone: Drone
    alert: Alert


class TestViewerHasNoActionControls:
    """One drone with an open alert for the whole class: the tests only look at it."""

    @pytest.fixture(scope="class")
    @classmethod
    def stranded(cls, suite_drones: DroneFactory) -> Stranded:
        drone = suite_drones.launch(name="Suite stranded")
        return Stranded(drone, suite_drones.lose_link(drone))

    def test_viewer_sees_a_drone_without_a_command_form_or_log(
        self, skyhaul: Skyhaul, stranded: Stranded
    ) -> None:
        fleet = skyhaul.viewer.ui.fleet.open()

        fleet.fleet.row(stranded.drone.id).select()

        expect(fleet.drone.name).to_have_text(stranded.drone.name)
        expect(fleet.command_form.root).to_have_count(0)
        expect(fleet.command_log.root).to_have_count(0)

    def test_viewer_sees_an_alert_without_a_way_to_acknowledge_or_remove_it(
        self, skyhaul: Skyhaul, stranded: Stranded
    ) -> None:
        fleet = skyhaul.viewer.ui.fleet.open()

        fleet.alerts.filter_by_drone(stranded.drone.id)

        row = fleet.alerts.row(stranded.alert.code)
        expect(row.message).to_be_visible()
        expect(row.acknowledge_button).to_have_count(0)
        expect(row.remove_button).to_have_count(0)
        expect(fleet.alerts.remove_filtered_button).to_have_count(0)
