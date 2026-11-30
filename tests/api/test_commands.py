"""Commands across the deployed stack: API, broker, drone, ingestor and the stores."""

from __future__ import annotations

import pytest

from tests.infra.api.client import SkyhaulApi
from tests.infra.api.models import FINAL_COMMAND_STATUSES, Command, CommandStatus
from tests.infra.drones.factory import DroneFactory
from tests.infra.skyhaul import Databases, Skyhaul


class TestCommands:
    @pytest.fixture(scope="class")
    @classmethod
    def sent(cls, suite_drones: DroneFactory, skyhaul_api: SkyhaulApi) -> Command:
        """ARM to a drone that nobody simulates, so what is stored is everything the stack
        does on its own. Its status moves on (TIMED_OUT) while the class runs: the tests
        read what does not change."""
        return skyhaul_api.drones.send(suite_drones.register().id, "ARM")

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

    def test_arm_command_to_a_simulated_drone_is_acknowledged_and_arms_it(
        self, skyhaul: Skyhaul
    ) -> None:
        drone = skyhaul.drones.launch()

        sent = skyhaul.dispatcher.api.drones.send(drone.id, "ARM")

        answered = skyhaul.waiter.wait_until(
            lambda: skyhaul.dispatcher.api.commands.get(sent.id),
            lambda command: command.status in FINAL_COMMAND_STATUSES,
            description=f"the drone's reply to ARM {sent.id}",
        )
        assert answered.status is CommandStatus.ACKED
        # The reply says it armed; the next heartbeat, through the ingestor into Redis, shows it.
        skyhaul.waiter.wait_until(
            lambda: skyhaul.db.redis.live_state(drone.id),
            lambda state: state is not None and state["armed"] is True,
            description=f"the live state of {drone.id} to be armed",
        )
