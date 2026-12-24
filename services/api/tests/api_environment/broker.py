from __future__ import annotations

import json
import time
from dataclasses import dataclass

import pika
from skyhaul_contracts.topology import COMMAND_EXCHANGE, drone_binding, routing_key

PUBLISHED_S = 10.0


@dataclass(frozen=True)
class Published:
    """One command message as the API put it on the broker."""

    routing_key: str
    envelope: dict[str, object]


class BrokerListener:
    """The broker listener of the design doc: reads the commands the app publishes, on a queue
    of its own bound to the command exchange for the drones it is told to listen to. No drone
    and no ingestor run in this layer; what a drone answers is the ingestor's integration tests
    and E2E's."""

    def __init__(self, parameters: pika.ConnectionParameters) -> None:
        self._connection = pika.BlockingConnection(parameters)
        self._channel = self._connection.channel()
        declared = self._channel.queue_declare("", exclusive=True, auto_delete=True)
        self._queue: str = declared.method.queue

    def listen(self, drone_id: str, only: str | None = None) -> None:
        """Every command for ``drone_id`` from now on lands on this listener's queue, or only
        the ``only`` ones (``"ARM"``): on a vhost with no other queue, the rest is unroutable."""
        key = drone_binding(drone_id) if only is None else routing_key(drone_id, only)
        self._channel.queue_bind(self._queue, COMMAND_EXCHANGE, routing_key=key)

    def next(self, timeout_s: float = PUBLISHED_S) -> Published:
        """The next command on the queue, in the order the app published them."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            method, _, body = self._channel.basic_get(self._queue, auto_ack=True)
            if method is not None:
                return Published(method.routing_key, json.loads(body))
            self._connection.process_data_events(time_limit=0.05)
        raise AssertionError(f"no command published within {timeout_s} s")

    def until(self, msg_id: str) -> list[Published]:
        """Every command up to and including the one with ``msg_id``. Send a command after the
        ones that must not be published and wait for it: the app publishes in order, so what
        has not arrived before it never will."""
        seen: list[Published] = []
        while not seen or seen[-1].envelope["msg_id"] != msg_id:
            seen.append(self.next())
        return seen

    def close(self) -> None:
        self._connection.close()
