"""A per-drone inbox. Staff sockets also receive traffic from every other worker."""

from collections.abc import Callable
from threading import Condition
from time import monotonic
from typing import Any

import socketio

Event = dict[str, Any]


class FleetEvents:
    def __init__(self, drone_id: str) -> None:
        self.drone_id = drone_id
        self._condition = Condition()
        self._pending: list[tuple[str, Event]] = []
        self._failure: str | None = None
        self._socket = socketio.Client(reconnection=False, request_timeout=5)
        for name in ("command.updated", "drone.state"):
            self._socket.on(name, self._handler(name), namespace="/fleet")
        self._socket.on("disconnect", self._disconnected, namespace="/fleet")

    def _handler(self, name: str) -> Callable[[Event], None]:
        def receive(data: Event) -> None:
            if data.get("drone_id") != self.drone_id:
                return
            with self._condition:
                if len(self._pending) >= 128:
                    self._failure = "owned event buffer overflowed"
                else:
                    self._pending.append((name, data))
                self._condition.notify_all()

        return receive

    def _disconnected(self, *reason: object) -> None:
        with self._condition:
            self._failure = "fleet socket disconnected"
            self._condition.notify_all()

    def connect(self, url: str, token: str) -> None:
        self._socket.connect(
            url,
            auth={"token": token},
            namespaces=["/fleet"],
            transports=["websocket"],
            wait_timeout=5,
        )

    def close(self) -> None:
        self._socket.disconnect()

    def wait(self, name: str, matches: Callable[[Event], bool], description: str) -> Event:
        deadline = monotonic() + 10
        with self._condition:
            while True:
                if self._failure:
                    raise RuntimeError(f"{self.drone_id}: {self._failure}")
                for index, (event_name, event) in enumerate(self._pending):
                    if event_name == name and matches(event):
                        self._pending.pop(index)
                        return event
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"{self.drone_id}: timed out waiting for {description}")
                self._condition.wait(remaining)
