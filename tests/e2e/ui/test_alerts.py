"""An alert's life on the page, from the drone that raises it to its removal.

The tray and the table show other tests' alerts too: each test looks at and removes only its own
drone's, by id.
"""

from __future__ import annotations

from playwright.sync_api import expect

from tests.e2e.ui.infra.facade import UiSkyhaul


class TestAlerts:
    def test_alert_a_drone_raises_reaches_the_open_page_and_the_dispatcher_acknowledges_it(
        self, skyhaul: UiSkyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        dispatcher = skyhaul.dispatcher
        alerts = dispatcher.ui.fleet.open().alerts

        alert = skyhaul.drones.raise_alert(courier, "GEOFENCE_BREACH")
        row = alerts.row(alert.id)
        expect(row.locators.code).to_have_text("Geofence breach")
        row.acknowledge()

        expect(row.locators.acknowledged_note).to_be_visible()
        (stored,) = dispatcher.api.alerts.list(drone_id=courier.id).data.items
        assert (stored.id, stored.acknowledged_by) == (alert.id, dispatcher.user.id)

    def test_removed_alert_leaves_the_server_and_a_colleagues_open_page(
        self, skyhaul: UiSkyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        alert = skyhaul.drones.raise_alert(courier, "GEOFENCE_BREACH")
        dispatcher = skyhaul.dispatcher
        alerts_page = dispatcher.ui.alerts.open()
        colleague_alerts = skyhaul.ui.fleet.open().alerts
        alerts_page.filter_by_drone(courier.id)
        expect(colleague_alerts.row(alert.id).locators.root).to_be_visible()
        expect(alerts_page.table.locators.rows).to_have_count(1)

        alerts_page.remove_filtered()

        expect(alerts_page.table.locators.rows).to_have_count(0)
        expect(colleague_alerts.locators.row(alert.id)).to_have_count(0)  # pushed: no reload
        # Removed on the server, not only hidden on these pages.
        assert dispatcher.api.alerts.list(drone_id=courier.id).data.items == ()
