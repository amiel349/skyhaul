"""A command to a drone whose radio link is cut: the stack accepts it, the simulated drone
drops it, and it ends as TIMED_OUT. The simulator's own fault, not a fake's silence."""

from __future__ import annotations

import pytest

from tests.infra.api.models import CommandStatus
from tests.infra.skyhaul import Skyhaul

LINK_LOST = "LINK_LOST"


@pytest.mark.real_sim
class TestCommandDuringLinkLoss:
    def test_command_sent_while_the_link_is_lost_is_accepted_and_ends_timed_out(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.launch()
        dispatcher = skyhaul.dispatcher
        events = skyhaul.events.listen(dispatcher, courier)

        alert = skyhaul.drones.lose_link(courier)

        # This drone's own alert, still open: the outage is confirmed before the command goes.
        assert (alert.drone_id, alert.code, alert.cleared_at) == (courier.id, LINK_LOST, None)
        sent = dispatcher.api.drones.send(courier.id, "ARM")
        assert sent.status is CommandStatus.SENT  # the broker took it; the drone never answers
        assert events.wait_for_command_end(sent).status is CommandStatus.TIMED_OUT
        assert dispatcher.api.commands.get(sent.id).status is CommandStatus.TIMED_OUT
