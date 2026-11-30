"""Commands across the deployed stack: API, broker, drone, ingestor and the stores."""

from __future__ import annotations

from tests.infra.api.models import FINAL_COMMAND_STATUSES, CommandStatus
from tests.infra.skyhaul import Skyhaul


def test_sent_command_is_broker_confirmed_stored_and_audited_under_its_sender(
    skyhaul: Skyhaul,
) -> None:
    # No drone answers to this id, so this is everything the stack does on its own.
    drone = skyhaul.drones.register()
    dispatcher = skyhaul.dispatcher

    command = dispatcher.api.drones.send(drone.id, "ARM")

    assert command.status is CommandStatus.SENT
    row = skyhaul.db.postgres.command(command.id)
    assert row is not None
    assert (row.status, row.requested_by) == ("SENT", dispatcher.user.id)
    (audit,) = skyhaul.db.postgres.command_audit(command.id)
    assert (audit.action, audit.outcome) == ("command.send", "success")
    assert audit.actor_user_id == dispatcher.user.id
    # One id links the HTTP request, the command message and the audit entry.
    assert audit.request_id == command.correlation_id == row.correlation_id


def test_arm_command_to_a_simulated_drone_is_acknowledged_and_arms_it(skyhaul: Skyhaul) -> None:
    drone = skyhaul.drones.launch()

    sent = skyhaul.dispatcher.api.drones.send(drone.id, "ARM")

    answered = skyhaul.waiter.wait_until(
        lambda: skyhaul.dispatcher.api.commands.get(sent.id),
        lambda command: command.status in FINAL_COMMAND_STATUSES,
        description=f"the drone's reply to ARM {sent.id}",
    )
    assert answered.status is CommandStatus.ACKED
    row = skyhaul.db.postgres.command(sent.id)
    assert row is not None
    assert row.status == "ACKED"
    # The reply says it armed; the next heartbeat, through the ingestor into Redis, shows it.
    skyhaul.waiter.wait_until(
        lambda: skyhaul.db.redis.live_state(drone.id),
        lambda state: state is not None and state["armed"] is True,
        description=f"the live state of {drone.id} to be armed",
    )
