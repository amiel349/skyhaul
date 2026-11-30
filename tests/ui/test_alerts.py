"""An alert's life on the page, from the drone that raises it to its removal.

The table shows other tests' alerts too: each test looks at, counts and removes only its own
drone's.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.infra.skyhaul import Skyhaul


class TestAlerts:
    def test_alert_a_drone_raises_reaches_the_open_page_and_the_dispatcher_acknowledges_it(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        dispatcher = skyhaul.dispatcher
        alerts = dispatcher.ui.fleet.open().alerts
        alerts.filter_by_drone(courier.id)

        alert = skyhaul.drones.raise_alert(courier, "GEOFENCE_BREACH")
        row = alerts.row(alert.id)
        expect(row.locators.code).to_have_text("GEOFENCE_BREACH")
        row.acknowledge()

        expect(row.locators.acknowledged_note).to_be_visible()
        (stored,) = dispatcher.api.alerts.list(drone_id=courier.id)
        assert (stored.id, stored.acknowledged_by) == (alert.id, dispatcher.user.id)

    def test_removed_alert_leaves_the_server_and_a_colleagues_open_page(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        alert = skyhaul.drones.raise_alert(courier, "GEOFENCE_BREACH")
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

    def test_low_battery_alert_leaves_the_open_alerts_once_the_battery_recovers(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.fake(battery_pct=18)
        fleet_page = skyhaul.dispatcher.ui.fleet.open()
        alerts = fleet_page.alerts
        alerts.filter_by_drone(courier.id)
        alert = skyhaul.drones.raise_alert(courier, "LOW_BATTERY")
        expect(alerts.row(alert.id).locators.root).to_be_visible()

        courier.set_battery(90)

        expect(fleet_page.fleet_list.row(courier.id).locators.battery).to_have_text("90%")
        # The table shows open alerts: the system cleared this one. Pushed, no reload.
        expect(alerts.row(alert.id).locators.root).to_have_count(0)
        (stored,) = skyhaul.api.alerts.list(drone_id=courier.id)
        assert stored.cleared_at is not None


@pytest.mark.real_sim
class TestLinkLossFault:
    def test_link_loss_injected_into_a_simulated_drone_raises_an_alert_on_the_open_page(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.launch()
        alerts = skyhaul.dispatcher.ui.fleet.open().alerts
        alerts.filter_by_drone(courier.id)

        alert = skyhaul.drones.lose_link(courier)

        expect(alerts.row(alert.id).locators.code).to_have_text("LINK_LOST")
        (stored,) = skyhaul.api.alerts.list(drone_id=courier.id)
        assert (stored.id, stored.code) == (alert.id, "LINK_LOST")
