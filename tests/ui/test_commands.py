"""A dispatcher commands a drone from the page."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.infra.api.models import CommandStatus
from tests.infra.drones.factory import DroneFactory, DroneReserve
from tests.infra.skyhaul import Skyhaul


class TestDispatcherCommands:
    @pytest.fixture(scope="class")
    @classmethod
    def reserve(cls, suite_drones: DroneFactory) -> DroneReserve:
        return suite_drones.reserve(2)

    def test_arm_then_take_off_from_the_form_are_acked_and_the_drone_leaves_the_ground(
        self, skyhaul: Skyhaul, reserve: DroneReserve
    ) -> None:
        courier = reserve.take()
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        row = fleet_page.fleet_list.row(courier.id)
        row.select()
        log = fleet_page.command_log

        fleet_page.command_form.send("ARM")
        expect(log.latest.locators.type).to_have_text("ARM")
        expect(log.latest.status.locators.text).to_have_text("ACKED")
        fleet_page.command_form.send("TAKEOFF", {"altitude_m": 15})

        expect(log.latest.locators.type).to_have_text("TAKEOFF")
        expect(log.latest.status.locators.text).to_have_text("ACKED")
        expect(row.locators.flight_state).to_have_text(re.compile(r"^(TAKING_OFF|HOVERING)$"))
        sent = dispatcher.api.drones.commands(courier.id)
        assert [(c.type, c.status, c.requested_by) for c in sent] == [
            ("TAKEOFF", CommandStatus.ACKED, dispatcher.user.id),
            ("ARM", CommandStatus.ACKED, dispatcher.user.id),
        ]

    def test_go_to_sent_from_the_form_to_a_flying_drone_is_acked(
        self, skyhaul: Skyhaul, reserve: DroneReserve
    ) -> None:
        courier = reserve.take()
        skyhaul.drones.take_off(courier)
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        fleet_page.fleet_list.row(courier.id).select()

        fleet_page.command_form.send(
            "GOTO", {"lat": courier.home.lat + 0.002, "lon": courier.home.lon, "altitude_m": 15}
        )

        expect(fleet_page.command_log.latest.locators.type).to_have_text("GOTO")
        expect(fleet_page.command_log.latest.status.locators.text).to_have_text("ACKED")
        latest = dispatcher.api.drones.commands(courier.id)[0]
        assert (latest.type, latest.status) == ("GOTO", CommandStatus.ACKED)
        assert latest.requested_by == dispatcher.user.id
