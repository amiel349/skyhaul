"""An alert's life on the page, from a fault in the drone to its removal."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.infra.skyhaul import Skyhaul


def test_link_loss_raises_an_alert_the_dispatcher_acknowledges_and_removes(
    skyhaul: Skyhaul,
) -> None:
    courier = skyhaul.drones.launch()
    dispatcher = skyhaul.dispatcher
    fleet = dispatcher.ui.fleet.open()
    # Other tests raise alerts too: this one looks at, counts and removes only its drone's.
    fleet.alerts.filter_by_drone(courier.id)

    alert = skyhaul.drones.lose_link(courier)

    expect(fleet.alerts.total).to_have_text("1")
    row = fleet.alerts.row(alert.code)

    row.acknowledge()

    expect(row.acknowledged_note).to_contain_text("Acknowledged by you")
    (acknowledged,) = dispatcher.api.alerts.list(drone_id=courier.id)
    assert (acknowledged.id, acknowledged.acknowledged_by) == (alert.id, dispatcher.user.id)

    fleet.alerts.remove_filtered()

    expect(fleet.alerts.rows).to_have_count(0)
    # Removed on the server, not only hidden on this page.
    assert dispatcher.api.alerts.list(drone_id=courier.id) == ()
