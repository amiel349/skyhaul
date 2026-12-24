"""An alert's end across the deployed stack. How one is raised, acknowledged and removed on the
page is ``tests/e2e/ui/test_alerts.py``."""

from __future__ import annotations

from tests.infra.skyhaul import Skyhaul

LOW_BATTERY = "LOW_BATTERY"
LOW_PCT = 18
RECOVERED_PCT = 90


class TestAlerts:
    def test_low_battery_alert_is_cleared_and_pushed_once_the_battery_recovers(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.fake(battery_pct=LOW_PCT)
        dispatcher = skyhaul.dispatcher
        alert = skyhaul.drones.raise_alert(courier, LOW_BATTERY)
        assert alert.cleared_at is None
        events = skyhaul.events.listen(dispatcher, courier)

        courier.set_battery(RECOVERED_PCT)

        events.wait_for(
            "drone.state",
            courier.id,
            lambda data: data["state"]["battery_pct"] == RECOVERED_PCT,
            description=f"{courier.id} at {RECOVERED_PCT}%",
        )
        events.wait_for(
            "alert.updated",
            courier.id,
            lambda data: data["id"] == alert.id and data["cleared_at"] is not None,
            description=f"the end of alert {alert.id}",
        )
        (stored,) = dispatcher.api.alerts.list(drone_id=courier.id).data.items
        assert (stored.id, stored.cleared_at is not None) == (alert.id, True)
