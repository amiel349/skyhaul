"""A dispatcher commands a drone from the page."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.infra.api.models import CommandStatus
from tests.infra.skyhaul import Skyhaul


def test_dispatcher_sends_a_command_from_the_form_and_sees_it_acked(skyhaul: Skyhaul) -> None:
    courier = skyhaul.drones.launch()
    dispatcher = skyhaul.dispatcher
    fleet = dispatcher.ui.fleet.open()
    fleet.fleet.row(courier.id).select()

    fleet.command_form.send("ARM")

    expect(fleet.command_log.latest.type).to_have_text("ARM")
    expect(fleet.command_log.latest.status.text).to_have_text("ACKED")
    (command,) = dispatcher.api.drones.commands(courier.id)
    assert (command.type, command.status) == ("ARM", CommandStatus.ACKED)
    assert command.requested_by == dispatcher.user.id
