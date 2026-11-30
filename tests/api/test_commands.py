"""Commands across the deployed stack: API, broker, drone, ingestor and the stores."""

from __future__ import annotations

from tests.infra.api.client import SkyhaulApi
from tests.infra.api.models import FINAL_COMMAND_STATUSES, CommandStatus
from tests.infra.flows.simulated_drone import launch_simulated_drone
from tests.infra.namespace import Namespace
from tests.infra.settings import Settings
from tests.infra.skyhaul import Skyhaul


def test_sent_command_is_broker_confirmed_stored_and_audited_under_its_sender(
    skyhaul: Skyhaul, namespace: Namespace, dispatcher_api: SkyhaulApi
) -> None:
    # No drone answers to this id, so this is everything the stack does on its own.
    spec = namespace.drone_spec()
    skyhaul.api.drones.register(spec.id, spec.name, spec.home)

    command = dispatcher_api.drones.send(spec.id, "ARM")

    assert command.status is CommandStatus.SENT
    row = skyhaul.db.postgres.command(command.id)
    assert row is not None
    assert (row.status, row.requested_by) == ("SENT", dispatcher_api.user.id)
    (audit,) = skyhaul.db.postgres.command_audit(command.id)
    assert (audit.action, audit.outcome) == ("command.send", "success")
    assert audit.actor_user_id == dispatcher_api.user.id
    # One id links the HTTP request, the command message and the audit entry.
    assert audit.request_id == command.correlation_id == row.correlation_id


def test_arm_command_to_a_simulated_drone_is_acknowledged_and_arms_it(
    skyhaul: Skyhaul, dispatcher_api: SkyhaulApi, settings: Settings
) -> None:
    drone = launch_simulated_drone(skyhaul, timeout=settings.timeouts.slow_operation)

    sent = dispatcher_api.drones.send(drone.id, "ARM")

    answered = skyhaul.waiter.wait_until(
        lambda: dispatcher_api.commands.get(sent.id),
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
