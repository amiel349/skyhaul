"""Commands across the deployed stack: API, broker, drone, ingestor, the stores and the
live events."""

from __future__ import annotations

import pytest

from tests.client.client import SkyhaulApi
from tests.client.models import Command, CommandStatus
from tests.infra.drones.factory import DroneFactory
from tests.infra.drones.replies import Nack, NoReply
from tests.infra.skyhaul import Databases, Skyhaul

LINK_LOST = "LINK_LOST"


class TestCommands:
    @pytest.fixture(scope="class")
    @classmethod
    def sent(cls, suite_drones: DroneFactory, skyhaul_api: SkyhaulApi) -> Command:
        """ARM to a drone that nobody simulates, so what is stored is everything the stack
        does on its own. Its status moves on (TIMED_OUT) while the class runs: the tests
        read what does not change."""
        return skyhaul_api.drones.send(suite_drones.register().id, "ARM").data

    def test_sent_command_is_broker_confirmed_and_stored_under_its_sender(
        self, skyhaul: Skyhaul, sent: Command
    ) -> None:
        row = skyhaul.db.postgres.command(sent.id)

        assert sent.status is CommandStatus.SENT  # the answer waits for the broker's confirm
        assert row is not None
        assert (row.requested_by, row.correlation_id) == (
            skyhaul.admin.user.id,
            sent.correlation_id,
        )

    def test_sent_command_is_audited_under_the_id_of_its_request(
        self, skyhaul: Skyhaul, skyhaul_db: Databases, sent: Command
    ) -> None:
        (audit,) = skyhaul_db.postgres.command_audit(sent.id)

        assert (audit.action, audit.outcome) == ("command.send", "success")
        assert audit.actor_user_id == skyhaul.admin.user.id
        # One id links the HTTP request, the command message and the audit entry.
        assert audit.request_id == sent.correlation_id


class TestCommandOutcomes:
    """How a command ends, as its sender hears it on the live events."""

    def test_command_the_drone_accepts_is_pushed_to_its_sender_as_acked(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        courier.fly_to(courier.home)
        dispatcher = skyhaul.dispatcher
        events = skyhaul.events.listen(dispatcher, courier)
        target = {"lat": courier.home.lat, "lon": courier.home.lon, "altitude_m": 15}

        sent = dispatcher.api.drones.send(courier.id, "GOTO", target).data

        assert events.wait_for_command_end(sent).status is CommandStatus.ACKED
        received = courier.wait_for_command("GOTO")
        assert (received.payload, received.correlation_id) == (target, sent.correlation_id)
        stored = dispatcher.api.commands.get(sent.id).data
        assert (stored.type, stored.status, stored.requested_by) == (
            "GOTO",
            CommandStatus.ACKED,
            dispatcher.user.id,
        )

    def test_command_the_drone_refuses_is_pushed_to_its_sender_as_nacked_with_the_reason(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        courier.on_command("ARM", reply=Nack("INVALID_STATE"))
        dispatcher = skyhaul.dispatcher
        events = skyhaul.events.listen(dispatcher, courier)

        sent = dispatcher.api.drones.send(courier.id, "ARM").data

        pushed = events.wait_for_command_end(sent)
        assert (pushed.status, pushed.nack_reason) == (CommandStatus.NACKED, "INVALID_STATE")
        stored = dispatcher.api.commands.get(sent.id).data
        assert (stored.status, stored.nack_reason) == (CommandStatus.NACKED, "INVALID_STATE")

    def test_command_the_drone_never_answers_is_pushed_to_its_sender_as_timed_out(
        self, skyhaul: Skyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        courier.on_command("ARM", reply=NoReply())
        dispatcher = skyhaul.dispatcher
        events = skyhaul.events.listen(dispatcher, courier)

        sent = dispatcher.api.drones.send(courier.id, "ARM").data

        courier.wait_for_command("ARM")  # it arrived: the silence is the drone's
        assert events.wait_for_command_end(sent).status is CommandStatus.TIMED_OUT
        assert dispatcher.api.commands.get(sent.id).data.status is CommandStatus.TIMED_OUT

    def test_drones_history_shows_every_command_newest_first(self, skyhaul: Skyhaul) -> None:
        courier = skyhaul.drones.fake()
        commands = skyhaul.dispatcher.api.drones

        sent = []
        for command_type in ("ARM", "LAND"):
            sent.append(commands.send(courier.id, command_type).data)
            courier.wait_for_command(command_type)

        history = commands.commands(courier.id).data.items
        assert [command.id for command in history] == sorted(
            (command.id for command in sent), reverse=True
        )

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
        events.wait_for(
            "alert.raised",
            courier.id,
            lambda data: (data["id"], data["code"]) == (alert.id, LINK_LOST),
            description=f"alert {alert.id}",
        )
        sent = dispatcher.api.drones.send(courier.id, "ARM").data
        assert sent.status is CommandStatus.SENT  # the broker took it; the drone never answers
        assert events.wait_for_command_end(sent).status is CommandStatus.TIMED_OUT
        assert dispatcher.api.commands.get(sent.id).data.status is CommandStatus.TIMED_OUT
