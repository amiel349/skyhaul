"""A fake drone's side of the message interface: pika and the Codec, and the only AMQP code
of the framework.

How a fake drone gets its own commands and nobody else's. ``fleet.cmd`` is a topic exchange,
and a queue gets a copy of every message that matches its bindings. Consumers only compete
for messages when they share a queue. So each channel declares a queue of its own, exclusive
to its connection, and binds it to ``drone.<id>.*`` for its fake drones alone:

- the simulator's queue ``drone_sim.cmd`` is never consumed here (the broker user may not),
  so nothing is taken from the simulator, and nothing it reads can be taken from a fake;
- the simulator still gets its own copy of a fake drone's command. It does not know the
  drone, so it stays silent (ADR 0006): only the fake answers. Fake ids come from the
  namespace's own range, which the simulator never spawns;
- the queue is deleted with the connection, and drops its oldest message when full: a stuck
  fake can never push back on the API's publisher.

The broker user (``tools/e2e_stack.py``) may declare, bind and read only queues with
``QUEUE_PREFIX``, read from ``fleet.cmd`` and publish to ``fleet.telemetry``. It cannot send a
command, so no test can set anything up through the command side of the interface.

A pika connection belongs to one thread: everything here runs on the radio's thread
(``radio.py``), except ``wake``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

import pika
from pydantic import BaseModel
from skyhaul_contracts.codec import Codec
from skyhaul_contracts.message import Message
from skyhaul_contracts.topology import (
    COMMAND_EXCHANGE,
    TELEMETRY_EXCHANGE,
    drone_binding,
    routing_key,
)
from skyhaul_contracts.types import MessageType, is_command

from tests.infra.artifacts.framework_log import FrameworkLog
from tests.infra.artifacts.redaction import Secret

QUEUE_PREFIX: Final = "e2e.drone."
QUEUE_ARGUMENTS: Final = {"x-max-length": 1000, "x-overflow": "drop-head"}
_REPLIES: Final = frozenset({MessageType.ACK, MessageType.NACK})

type OnCommand = Callable[[Message[BaseModel]], None]


class BrokerError(Exception):
    """The broker could not be used. It never holds the URL or its password."""


def amqp_connection(url: Secret, timeout: float) -> Any:
    parameters = pika.URLParameters(url.reveal())
    parameters.socket_timeout = timeout
    parameters.stack_timeout = timeout
    # A broker that blocks publishers (a resource alarm) must not pin the thread.
    parameters.blocked_connection_timeout = timeout
    parameters.client_properties = {"connection_name": "skyhaul-e2e fake drones"}
    return pika.BlockingConnection(parameters)


class BrokerChannel:
    def __init__(
        self,
        url: Secret,
        name: str,
        codec: Codec,
        log: FrameworkLog,
        *,
        timeout: float,
        connect: Callable[[Secret, float], Any] = amqp_connection,
    ) -> None:
        """``name`` must be unique on the broker: it names the channel's own queue.
        ``timeout`` bounds connecting."""
        self.queue = f"{QUEUE_PREFIX}{name}"
        self._url = url
        self._codec = codec
        self._log = log
        self._timeout = timeout
        self._connect = connect
        self._connection: Any = None
        self._channel: Any = None

    def open(self, on_command: OnCommand) -> None:
        try:
            self._connection = self._connect(self._url, self._timeout)
        except Exception as exc:
            # `from None`: pika's frames and some of its messages hold the URL.
            raise BrokerError(f"cannot connect to the broker: {type(exc).__name__}") from None
        channel = self._connection.channel()
        # A publish returns once the broker has the message, and fails if it cannot route it.
        channel.confirm_delivery()
        channel.queue_declare(
            self.queue, exclusive=True, auto_delete=True, arguments=dict(QUEUE_ARGUMENTS)
        )

        def deliver(_channel: Any, method: Any, _properties: Any, body: bytes) -> None:
            on_command(self._decode(method.routing_key, body))

        # No ack: this queue holds a copy nobody else waits for.
        channel.basic_consume(self.queue, deliver, auto_ack=True)
        self._channel = channel

    def bind(self, drone_id: str) -> None:
        """From now on, commands to ``drone_id`` come to this channel's queue too."""
        self._channel.queue_bind(self.queue, COMMAND_EXCHANGE, routing_key=drone_binding(drone_id))

    def unbind(self, drone_id: str) -> None:
        self._channel.queue_unbind(
            self.queue, COMMAND_EXCHANGE, routing_key=drone_binding(drone_id)
        )

    def publish(self, message: Message[BaseModel]) -> None:
        """Telemetry, replies included. Encoded by the Codec, so nothing that breaks the
        contract can be sent."""
        body = self._codec.encode(message)
        self._channel.basic_publish(
            TELEMETRY_EXCHANGE,
            routing_key(message.drone_id, message.type.value),
            body,
            properties=self._codec.amqp_properties(message, persistent=message.type in _REPLIES),
            mandatory=True,
        )
        if message.type is not MessageType.HEARTBEAT:  # one a second would drown the log
            self._record("broker_publish", message)

    def wait(self, seconds: float | None) -> None:
        """Block until a command arrives, ``wake`` is called or ``seconds`` pass (None: no
        limit), and run what arrived."""
        self._connection.process_data_events(time_limit=seconds)

    def wake(self, callback: Callable[[], None]) -> None:
        """Run ``callback`` on the channel's thread, ending its ``wait`` at once. The only
        method another thread may call."""
        self._connection.add_callback_threadsafe(callback)

    def close(self) -> None:
        connection, self._connection = self._connection, None
        if connection is not None and connection.is_open:
            connection.close()

    def _decode(self, key: str, body: bytes) -> Message[BaseModel]:
        """A delivery that is not a valid command to the drone it is routed to is a bug in
        whoever sent it, and raises."""
        message = self._codec.decode(body)
        expected = routing_key(message.drone_id, message.type.value)
        if not is_command(message.type) or key != expected:
            raise BrokerError(f"a {message.type} for {message.drone_id} was routed as {key}")
        self._record("broker_command", message)
        return message

    def _record(self, event: str, message: Message[BaseModel]) -> None:
        self._log.record(
            event,
            type=message.type.value,
            drone_id=message.drone_id,
            msg_id=message.msg_id,
            correlation_id=message.correlation_id,
        )
