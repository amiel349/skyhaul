"""A dispatcher commands a drone from the page."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.infra.api.models import CommandStatus, GeoPoint
from tests.infra.drones.replies import Nack
from tests.infra.skyhaul import Skyhaul

NORTH_DEGREES = 0.002
REFUSAL = "battery reserve too small for this flight"


class TestDispatcherCommands:
    def test_go_to_sent_from_the_form_reaches_the_flying_drone_and_is_shown_acked(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        courier.fly_to(courier.home)
        target = GeoPoint(lat=round(courier.home.lat + NORTH_DEGREES, 6), lon=courier.home.lon)
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        fleet_page.fleet_list.row(courier.id).select()

        fleet_page.command_form.send(
            "GOTO", {"lat": target.lat, "lon": target.lon, "altitude_m": 15}
        )

        # What was typed is what the drone got, through the API and the broker.
        received = courier.wait_for_command("GOTO")
        assert received.payload == {"lat": target.lat, "lon": target.lon, "altitude_m": 15}
        latest = fleet_page.command_log.latest
        expect(latest.locators.type).to_have_text("GOTO")
        expect(latest.status.locators.text).to_have_attribute("data-state", "ACKED")
        (stored,) = dispatcher.api.drones.commands(courier.id)
        assert (stored.type, stored.status) == ("GOTO", CommandStatus.ACKED)
        assert (stored.requested_by, stored.correlation_id) == (
            dispatcher.user.id,
            received.correlation_id,
        )

    def test_command_the_drone_refuses_is_shown_nacked_with_its_reason(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        courier.on_command("ARM", reply=Nack("BATTERY_TOO_LOW", detail=REFUSAL))
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        fleet_page.fleet_list.row(courier.id).select()

        fleet_page.command_form.send("ARM")

        latest = fleet_page.command_log.latest
        expect(latest.status.locators.text).to_have_attribute("data-state", "NACKED")
        expect(latest.locators.nack_reason).to_have_text("BATTERY_TOO_LOW")
        (stored,) = dispatcher.api.drones.commands(courier.id)
        assert (stored.status, stored.nack_reason) == (CommandStatus.NACKED, "BATTERY_TOO_LOW")


@pytest.mark.real_sim
class TestRealDroneCommands:
    def test_arm_then_take_off_from_the_form_are_acked_and_the_drone_leaves_the_ground(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.launch()
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        row = fleet_page.fleet_list.row(courier.id)
        row.select()
        log = fleet_page.command_log

        fleet_page.command_form.send("ARM")
        expect(log.latest.locators.type).to_have_text("ARM")
        expect(log.latest.status.locators.text).to_have_attribute("data-state", "ACKED")
        fleet_page.command_form.send("TAKEOFF", {"altitude_m": 15})

        expect(log.latest.locators.type).to_have_text("TAKEOFF")
        expect(log.latest.status.locators.text).to_have_attribute("data-state", "ACKED")
        expect(row.locators.flight_state).to_have_attribute(
            "data-state", re.compile(r"^(TAKING_OFF|HOVERING)$")
        )
        sent = dispatcher.api.drones.commands(courier.id)
        assert [(c.type, c.status, c.requested_by) for c in sent] == [
            ("TAKEOFF", CommandStatus.ACKED, dispatcher.user.id),
            ("ARM", CommandStatus.ACKED, dispatcher.user.id),
        ]
