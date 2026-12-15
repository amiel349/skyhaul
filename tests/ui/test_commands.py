"""A dispatcher commands a drone from the page."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from tests.infra.api.models import CommandStatus, Drone, GeoPoint
from tests.infra.drones.factory import DroneFactory, DroneReserve
from tests.infra.drones.replies import Nack, NoReply
from tests.infra.utils.geo import distance_m
from tests.ui.infra.facade import UiSkyhaul

NORTH_DEGREES = 0.002
REFUSAL = "battery reserve too small for this flight"
SHORT_FLIGHT_DEGREES = 0.001
ARRIVAL_RADIUS_M = 3


def _hovering_at(drone: Drone, target: GeoPoint) -> bool:
    state = drone.state
    return (
        state is not None
        and state.flight_state == "HOVERING"
        and state.position is not None
        and distance_m(state.position, target) <= ARRIVAL_RADIUS_M
    )


class TestDispatcherCommands:
    def test_go_to_sent_from_the_form_reaches_the_flying_drone_and_is_shown_acked(
        self, skyhaul: UiSkyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        courier.fly_to(courier.home)
        target = GeoPoint(lat=round(courier.home.lat + NORTH_DEGREES, 6), lon=courier.home.lon)
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        row = fleet_page.fleet_list.row(courier.id)
        row.select()
        expect(row.locators.flight_state).to_have_attribute("data-state", "HOVERING")

        fleet_page.command_form.send(
            "GOTO", {"lat": target.lat, "lon": target.lon, "altitude_m": 15}
        )

        # What was typed is what the drone got, through the API and the broker.
        received = courier.wait_for_command("GOTO")
        assert received.payload == {"lat": target.lat, "lon": target.lon, "altitude_m": 15}
        latest = fleet_page.command_log.latest
        expect(latest.locators.type).to_have_text("Go to")
        expect(latest.status.locators.text).to_have_attribute("data-state", "ACKED")
        (stored,) = dispatcher.api.drones.commands(courier.id)
        assert (stored.type, stored.status) == ("GOTO", CommandStatus.ACKED)
        assert (stored.requested_by, stored.correlation_id) == (
            dispatcher.user.id,
            received.correlation_id,
        )

    def test_command_the_drone_refuses_is_shown_nacked_with_its_reason(
        self, skyhaul: UiSkyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        courier.on_command("ARM", reply=Nack("BATTERY_TOO_LOW", detail=REFUSAL))
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        fleet_page.fleet_list.row(courier.id).select()

        fleet_page.command_form.send("ARM")

        latest = fleet_page.command_log.latest
        expect(latest.status.locators.text).to_have_attribute("data-state", "NACKED")
        expect(latest.locators.nack_reason).to_have_text("Battery too low")
        (stored,) = dispatcher.api.drones.commands(courier.id)
        assert (stored.status, stored.nack_reason) == (CommandStatus.NACKED, "BATTERY_TOO_LOW")

    def test_command_that_gets_no_answer_after_moving_on_reaches_the_bell_and_opens_its_drone(
        self, skyhaul: UiSkyhaul
    ) -> None:
        courier, scout = skyhaul.drones.fake(), skyhaul.drones.fake()
        courier.on_command("ARM", reply=NoReply())
        fleet_page = skyhaul.dispatcher.ui.fleet.open()
        fleet_page.fleet_list.row(courier.id).select()
        fleet_page.command_form.send("ARM")
        courier.wait_for_command("ARM")

        # The dispatcher moves on before the drone's silence becomes TIMED_OUT.
        fleet_page.fleet_list.row(scout.id).select()

        # The bell, not the toast: the toast shows only the newest event of every drone the
        # dispatcher sees, so parallel tests replace it (issue #298). Its wording and Show are
        # FlightNotifications.test.ts's.
        notice = f"Arm got no answer from {courier.name}"
        fleet_page.locators.notification_bell.click()
        expect(fleet_page.locators.notification_saying(notice)).to_contain_text("No answer")
        fleet_page.locators.notification_link(notice).click()
        expect(fleet_page.fleet_list.row(courier.id).locators.root).to_have_attribute(
            "aria-pressed", "true"
        )

    @pytest.fixture(scope="class")
    @classmethod
    def reserve(cls, suite_drones: DroneFactory) -> DroneReserve:
        return suite_drones.reserve(2)

    @pytest.mark.real_sim
    def test_arm_then_take_off_from_the_form_are_acked_and_the_drone_leaves_the_ground(
        self, skyhaul: UiSkyhaul, reserve: DroneReserve
    ) -> None:
        courier = reserve.take()
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        row = fleet_page.fleet_list.row(courier.id)
        row.select()
        log = fleet_page.command_log

        fleet_page.command_form.send("ARM")
        expect(log.latest.locators.type).to_have_text("Arm")
        expect(log.latest.status.locators.text).to_have_attribute("data-state", "ACKED")
        fleet_page.command_form.send("TAKEOFF", {"altitude_m": 15})

        expect(log.latest.locators.type).to_have_text("Take off")
        expect(log.latest.status.locators.text).to_have_attribute("data-state", "ACKED")
        expect(row.locators.flight_state).to_have_attribute(
            "data-state", re.compile(r"^(TAKING_OFF|HOVERING)$")
        )
        sent = dispatcher.api.drones.commands(courier.id)
        assert [(c.type, c.status, c.requested_by) for c in sent] == [
            ("TAKEOFF", CommandStatus.ACKED, dispatcher.user.id),
            ("ARM", CommandStatus.ACKED, dispatcher.user.id),
        ]

    @pytest.mark.real_sim
    def test_one_go_to_takes_a_landed_drone_to_its_destination(
        self, skyhaul: UiSkyhaul, reserve: DroneReserve
    ) -> None:
        courier = reserve.take()
        target = GeoPoint(
            lat=round(courier.home.lat + SHORT_FLIGHT_DEGREES, 6), lon=round(courier.home.lon, 6)
        )
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        row = fleet_page.fleet_list.row(courier.id)
        row.select()
        expect(row.locators.flight_state).to_have_attribute("data-state", "LANDED")

        fleet_page.command_form.send(
            "GOTO", {"lat": target.lat, "lon": target.lon, "altitude_m": 8}
        )

        latest = fleet_page.command_log.latest
        expect(latest.locators.type).to_have_text("Go to")
        expect(latest.status.locators.text).to_have_attribute("data-state", "ACKED")
        skyhaul.drones.wait_for_flight(
            lambda: dispatcher.api.drones.get(courier.id),
            lambda drone: _hovering_at(drone, target),
            description=f"{courier.id} to take off and hover at the Go to point",
        )
        expect(row.locators.flight_state).to_have_attribute("data-state", "HOVERING")
        sent = dispatcher.api.drones.commands(courier.id)
        assert [(command.type, command.status) for command in sent] == [
            ("GOTO", CommandStatus.ACKED),
            ("TAKEOFF", CommandStatus.ACKED),
            ("ARM", CommandStatus.ACKED),
        ]
        assert len({command.correlation_id for command in sent}) == 1
        expect(row.locators.outcome).to_have_text(re.compile(r"^Arrived"))
        fleet_page.locators.notification_bell.click()
        expect(fleet_page.locators.notification_for(courier.name)).to_contain_text("Arrived")
