"""How a command ends, as its sender hears it on the live events: from a fake drone that
accepts, refuses or stays silent, and from the simulator with its radio link cut."""

from __future__ import annotations

import pytest

from tests.infra.api.models import CommandStatus
from tests.infra.drones.replies import Nack, NoReply
from tests.infra.skyhaul import Skyhaul

LINK_LOST = "LINK_LOST"


class TestCommandOutcomes:
    """How a command ends, as its sender hears it on the live events."""

    def test_command_the_drone_accepts_is_pushed_to_its_sender_as_acked(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        dispatcher = skyhaul.dispatcher
        events = skyhaul.events.listen(dispatcher, courier)

        sent = dispatcher.api.drones.send(courier.id, "ARM")

        assert events.wait_for_command_end(sent).status is CommandStatus.ACKED
        assert courier.wait_for_command("ARM").correlation_id == sent.correlation_id
        assert dispatcher.api.commands.get(sent.id).status is CommandStatus.ACKED

    def test_command_the_drone_refuses_is_pushed_to_its_sender_as_nacked_with_the_reason(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        courier.on_command("ARM", reply=Nack("INVALID_STATE"))
        dispatcher = skyhaul.dispatcher
        events = skyhaul.events.listen(dispatcher, courier)

        sent = dispatcher.api.drones.send(courier.id, "ARM")

        pushed = events.wait_for_command_end(sent)
        assert (pushed.status, pushed.nack_reason) == (CommandStatus.NACKED, "INVALID_STATE")
        stored = dispatcher.api.commands.get(sent.id)
        assert (stored.status, stored.nack_reason) == (CommandStatus.NACKED, "INVALID_STATE")

    def test_command_the_drone_never_answers_is_pushed_to_its_sender_as_timed_out(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        courier.on_command("ARM", reply=NoReply())
        dispatcher = skyhaul.dispatcher
        events = skyhaul.events.listen(dispatcher, courier)

        sent = dispatcher.api.drones.send(courier.id, "ARM")

        courier.wait_for_command("ARM")  # it arrived: the silence is the drone's
        assert events.wait_for_command_end(sent).status is CommandStatus.TIMED_OUT
        assert dispatcher.api.commands.get(sent.id).status is CommandStatus.TIMED_OUT

    @pytest.mark.real_sim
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
