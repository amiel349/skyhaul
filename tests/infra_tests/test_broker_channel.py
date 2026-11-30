"""What the fake drones declare, bind and may do on the broker, without a broker: the routing
that gives them their own commands and nobody else's, and the permissions of their user."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from skyhaul_contracts.codec import Codec
from skyhaul_contracts.errors import DecodeError
from skyhaul_contracts.topology import (
    COMMAND_EXCHANGE,
    DEAD_LETTER_EXCHANGE,
    DEAD_LETTER_QUEUE,
    INGESTOR_QUEUE,
    SIM_COMMAND_QUEUE,
    TELEMETRY_EXCHANGE,
)
from skyhaul_contracts.types import MessageType
from skyhaul_contracts.v1 import ArmPayload, BatteryPayload

from tests.infra.artifacts.framework_log import FrameworkLog
from tests.infra.artifacts.redaction import Redactor, Secret
from tests.infra.drones.broker import QUEUE_PREFIX, BrokerChannel, BrokerError
from tools import e2e_stack
from tools.e2e_stack import DRONE_PERMISSIONS, DRONE_USER, Stack, StackError

PASSWORD = "-".join(["canary", "broker", "5f6a7b"])
URL = Secret(f"amqp://{DRONE_USER}:{PASSWORD}@127.0.0.1:1/%2F")
CODEC = Codec()


def _channel(connection: Any) -> BrokerChannel:
    log = FrameworkLog(Redactor())
    return BrokerChannel(URL, "e1", CODEC, log, timeout=1, connect=lambda *_: connection)


def _opened(received: list[Any]) -> tuple[BrokerChannel, MagicMock]:
    connection = MagicMock()
    broker = _channel(connection)
    broker.open(received.append)
    return broker, connection.channel.return_value


def _deliver(amqp: MagicMock, key: str, body: bytes) -> None:
    deliver = amqp.basic_consume.call_args.args[1]
    deliver(amqp, MagicMock(routing_key=key), None, body)


def _arm(drone_id: str) -> bytes:
    return CODEC.encode(CODEC.new(MessageType.ARM, drone_id, ArmPayload(), None))


def test_it_consumes_only_a_queue_of_its_own_that_goes_with_the_connection() -> None:
    _, amqp = _opened([])

    amqp.queue_declare.assert_called_once_with(
        "e2e.drone.e1",
        exclusive=True,
        auto_delete=True,
        # Full means the oldest goes: it can never make the API's publish fail.
        arguments={"x-max-length": 1000, "x-overflow": "drop-head"},
    )
    assert amqp.basic_consume.call_args.args[0] == "e2e.drone.e1"
    amqp.confirm_delivery.assert_called_once_with()


def test_it_binds_one_drone_at_a_time_never_every_drone() -> None:
    broker, amqp = _opened([])

    broker.bind("e1-d901")

    amqp.queue_bind.assert_called_once_with(
        "e2e.drone.e1", COMMAND_EXCHANGE, routing_key="drone.e1-d901.*"
    )


def test_telemetry_is_encoded_and_published_to_the_telemetry_exchange() -> None:
    broker, amqp = _opened([])
    payload = BatteryPayload(charge_pct=50.0, est_remaining_s=600)
    message = CODEC.new(MessageType.BATTERY, "e1-d901", payload, None)

    broker.publish(message)

    exchange, key, body = amqp.basic_publish.call_args.args
    assert (exchange, key) == (TELEMETRY_EXCHANGE, "drone.e1-d901.BATTERY")
    assert CODEC.decode(body) == message
    assert amqp.basic_publish.call_args.kwargs["mandatory"] is True


def test_a_delivered_command_is_decoded_and_handed_on() -> None:
    received: list[Any] = []
    _, amqp = _opened(received)

    _deliver(amqp, "drone.e1-d901.ARM", _arm("e1-d901"))

    (command,) = received
    assert (command.type, command.drone_id) == (MessageType.ARM, "e1-d901")


@pytest.mark.parametrize(
    ("key", "body", "error"),
    [
        ("drone.e1-d901.ARM", b"{}", DecodeError),
        ("drone.e1-d902.ARM", _arm("e1-d901"), BrokerError),
    ],
    ids=["not-a-message", "routed-to-another-drone"],
)
def test_a_delivery_that_breaks_the_contract_raises(
    key: str, body: bytes, error: type[Exception]
) -> None:
    received: list[Any] = []
    _, amqp = _opened(received)

    with pytest.raises(error):
        _deliver(amqp, key, body)

    assert received == []


def test_a_failed_connection_never_shows_the_url_or_its_password() -> None:
    def refuse(url: Secret, timeout: float) -> Any:
        raise ConnectionError(f"could not connect to {url.reveal()}")

    broker = BrokerChannel(URL, "e1", CODEC, FrameworkLog(Redactor()), timeout=1, connect=refuse)

    with pytest.raises(BrokerError, match="ConnectionError") as raised:
        broker.open(lambda _: None)

    assert PASSWORD not in str(raised.value)
    assert raised.value.__cause__ is None
    assert raised.value.__suppress_context__


# --- the broker user ------------------------------------------------------------------------


def _allowed(permission: str, name: str) -> bool:
    configure, write, read = DRONE_PERMISSIONS
    pattern = {"configure": configure, "write": write, "read": read}[permission]
    return re.search(pattern, name) is not None


def test_the_broker_user_may_do_what_a_fake_drone_does() -> None:
    queue = f"{QUEUE_PREFIX}e1"

    assert _allowed("configure", queue)
    assert _allowed("write", queue)  # bind: write on the queue, read on the exchange
    assert _allowed("read", COMMAND_EXCHANGE)
    assert _allowed("read", queue)  # consume
    assert _allowed("write", TELEMETRY_EXCHANGE)


@pytest.mark.parametrize(
    ("permission", "name"),
    [
        ("read", SIM_COMMAND_QUEUE),  # cannot take the simulator's commands
        ("read", INGESTOR_QUEUE),
        ("read", DEAD_LETTER_QUEUE),
        ("write", COMMAND_EXCHANGE),  # cannot send a command
        ("write", "amq.default"),  # nor put one straight into a queue
        ("write", ""),
        ("write", SIM_COMMAND_QUEUE),
        ("write", DEAD_LETTER_EXCHANGE),
        ("configure", SIM_COMMAND_QUEUE),
        ("configure", TELEMETRY_EXCHANGE),
        ("configure", "e2eXdroneXother"),
    ],
)
def test_the_broker_user_may_do_nothing_else(permission: str, name: str) -> None:
    assert not _allowed(permission, name)


class FakeRabbit:
    def __init__(self, *users: str) -> None:
        self.users = users
        self.calls: list[tuple[list[str], str | None]] = []

    def __call__(self, command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((command, options["input"]))
        listed = json.dumps([{"user": user, "tags": []} for user in self.users])
        return subprocess.CompletedProcess(command, 0, stdout=listed)


@pytest.mark.parametrize(
    ("existing", "action"), [((), "add_user"), ((DRONE_USER,), "change_password")]
)
def test_the_stack_creates_the_user_with_the_password_on_standard_input_only(
    existing: tuple[str, ...], action: str, tmp_path: Path
) -> None:
    (tmp_path / ".env.e2e").write_text(f"E2E_AMQP_DRONE_PASSWORD={PASSWORD}\n")
    rabbit = FakeRabbit(*existing)

    Stack(root=tmp_path, runner=rabbit, env={}).ensure_drone_user()

    assert all(PASSWORD not in " ".join(command) for command, _ in rabbit.calls)
    assert [(c[-2], c[-1], given) for c, given in rabbit.calls[1:2]] == [
        (action, DRONE_USER, f"{PASSWORD}\n")
    ]
    granted, _ = rabbit.calls[2]
    expected = ["set_permissions", "-p", "/", DRONE_USER, *DRONE_PERMISSIONS]
    assert granted[-len(expected) :] == expected
    projects = {tuple(command[:4]) for command, _ in rabbit.calls}
    assert projects == {("docker", "compose", "-p", e2e_stack.PROJECT)}


def test_an_env_file_without_the_broker_password_says_how_to_regenerate_it(
    tmp_path: Path,
) -> None:
    (tmp_path / ".env.e2e").write_text("POSTGRES_DB=x\n")

    with pytest.raises(StackError, match="FRESH=1"):
        Stack(root=tmp_path, runner=FakeRabbit(), env={}).ensure_drone_user()
