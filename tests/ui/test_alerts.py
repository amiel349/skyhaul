"""An alert's life on the page, from a fault in the drone to its removal."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.infra.drones.factory import DroneFactory, DroneReserve
from tests.infra.skyhaul import Skyhaul


class TestAlerts:
    """The table shows other tests' alerts too: each test looks at, counts and removes only
    its own drone's."""

    @pytest.fixture(scope="class")
    @classmethod
    def reserve(cls, suite_drones: DroneFactory) -> DroneReserve:
        return suite_drones.reserve(2)

    def test_link_loss_raises_an_alert_on_the_open_page_that_the_dispatcher_acknowledges(
        self, skyhaul: Skyhaul, reserve: DroneReserve
    ) -> None:
        courier = reserve.take()
        dispatcher = skyhaul.dispatcher
        alerts = dispatcher.ui.fleet.open().alerts
        alerts.filter_by_drone(courier.id)

        alert = reserve.lose_link(courier)
        row = alerts.row(alert.id)
        expect(row.locators.code).to_have_text("LINK_LOST")
        row.acknowledge()

        expect(row.locators.acknowledged_note).to_be_visible()
        (stored,) = dispatcher.api.alerts.list(drone_id=courier.id)
        assert (stored.id, stored.acknowledged_by) == (alert.id, dispatcher.user.id)

    def test_removed_alert_leaves_the_server_and_a_colleagues_open_page(
        self, skyhaul: Skyhaul, reserve: DroneReserve
    ) -> None:
        courier = reserve.take()
        alert = reserve.lose_link(courier)
        dispatcher = skyhaul.dispatcher
        alerts = dispatcher.ui.fleet.open().alerts
        colleague_alerts = skyhaul.ui.fleet.open().alerts
        alerts.filter_by_drone(courier.id)
        colleague_alerts.filter_by_drone(courier.id)
        expect(colleague_alerts.row(alert.id).locators.root).to_be_visible()
        expect(alerts.locators.total).to_have_text("1")

        alerts.remove_filtered()

        expect(alerts.locators.rows).to_have_count(0)
        expect(colleague_alerts.locators.rows).to_have_count(0)  # pushed: no reload
        # Removed on the server, not only hidden on these pages.
        assert dispatcher.api.alerts.list(drone_id=courier.id) == ()
