"""The live events the API pushes on Socket.IO (``/fleet``), as one actor receives them.

For what is pushed and has no UI to ``expect``, or in an API test. An actor hears of every
drone its role may see, other tests' drones included, so a listener is opened for named
drones and drops everything else before it is buffered: another test's traffic can neither
match a wait nor fill the buffer.

``connect`` returns once the server has put the socket in its rooms, so a listener opened
before an action misses nothing the action causes. It never reconnects: what was pushed while
it was away would be lost, so a disconnect fails the waits, and the test at teardown.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Protocol

import socketio

from tests.client.events.mailbox import Mailbox
from tests.client.framework_log import FrameworkLog
from tests.client.models import FINAL_COMMAND_STATUSES, Command
from tests.client.transport import TokenSource

NAMESPACE: Final = "/fleet"
COMMAND_UPDATED: Final = "command.updated"
CAPACITY: Final = 2000
"""A drone pushes its state about once a second, so this is many minutes of a few drones."""
_SUMMARY_KEYS: Final = (
    "id",
    "status",
    "state",
    "code",
    "nack_reason",
    "correlation_id",
    "namespace",
)


class EventListenerError(AssertionError):
    """The listener could not hear what the system pushed."""


@dataclass(frozen=True)
class Event:
    name: str
    drone_id: str
    """Empty for an event that names its namespace instead of a drone (``alert.removed``)."""
    data: Mapping[str, Any]

    def is_about(self, drone_id: str) -> bool:
        """Of this drone, or of its namespace when the event names no drone."""
        if self.drone_id:
            return self.drone_id == drone_id
        return self.data.get("namespace") == namespace_of(drone_id)

    def summary(self) -> str:
        """Which event it was: ids and states only, never the whole payload."""
        facts = [
            f"{key}={self.data[key]}"
            for key in _SUMMARY_KEYS
            if isinstance(self.data.get(key), str)
        ]
        return " ".join([self.name, self.drone_id, *facts])


def namespace_of(drone_id: str) -> str:
    """The part of a drone id before its first ``-`` (``ab12-d001`` is ``ab12``)."""
    return drone_id.split("-", 1)[0]


class SocketClient(Protocol):
    """The part of ``socketio.Client`` the listener uses."""

    def on(self, event: str, handler: Callable[..., None], namespace: str) -> object: ...

    def connect(
        self,
        url: str,
        *,
        auth: Mapping[str, str],
        namespaces: list[str],
        transports: list[str],
        wait_timeout: float,
    ) -> None: ...

    def disconnect(self) -> None: ...


def new_socket_client() -> SocketClient:
    # No reconnection (see above), and no signal handler of its own inside pytest.
    client: SocketClient = socketio.Client(reconnection=False, handle_sigint=False)
    return client


class EventListener:
    def __init__(
        self,
        client: SocketClient,
        url: str,
        token: TokenSource,
        drone_ids: Iterable[str],
        *,
        log: FrameworkLog,
        redact: Callable[[str], str],
        timeout: float,
        connect_timeout: float,
        capacity: int = CAPACITY,
    ) -> None:
        self._client = client
        self._url = url
        self._token = token
        self._drone_ids = frozenset(drone_ids)
        if not self._drone_ids:
            raise ValueError("name the drones to listen for: a listener hears only its own")
        self._namespaces = frozenset(namespace_of(drone_id) for drone_id in self._drone_ids)
        self._log = log
        self._redact = redact
        self._timeout = timeout
        self._connect_timeout = connect_timeout
        self._mailbox: Mailbox[Event] = Mailbox(
            capacity=capacity, redact=redact, summarize=Event.summary
        )
        self._closing = False

    def connect(self) -> None:
        """Returns once the socket is connected and hears what follows."""
        self._client.on("*", self._receive, namespace=NAMESPACE)
        self._client.on("disconnect", self._disconnected, namespace=NAMESPACE)
        try:
            self._client.connect(
                self._url,
                # The only place the server accepts a token: never the URL.
                auth={"token": self._token.bearer().reveal()},
                namespaces=[NAMESPACE],
                transports=["websocket"],
                wait_timeout=self._connect_timeout,
            )
        except Exception as exc:
            # `from None`: the client's frames hold the token.
            raise EventListenerError(
                self._redact(f"could not connect to the live events: {type(exc).__name__}: {exc}")
            ) from None

    def wait_for(
        self,
        name: str,
        drone_id: str,
        where: Callable[[Mapping[str, Any]], bool],
        *,
        description: str,
        timeout: float | None = None,
    ) -> Event:
        """The first ``name`` event of ``drone_id`` that ``where`` accepts, whether it arrived
        before this call or arrives within the event timeout."""
        if drone_id not in self._drone_ids:
            raise ValueError(f"this listener does not listen for {drone_id}")
        event = self._mailbox.wait_for(
            lambda e: e.name == name and e.is_about(drone_id) and where(e.data),
            description=description,
            timeout=self._timeout if timeout is None else timeout,
        )
        self._log.record(
            "event_awaited",
            name=name,
            drone_id=drone_id,
            correlation_id=event.data.get("correlation_id"),
        )
        return event

    def arrived(
        self,
        name: str,
        drone_id: str,
        where: Callable[[Mapping[str, Any]], bool] = lambda _: True,
    ) -> tuple[Event, ...]:
        """Every ``name`` event of ``drone_id`` that ``where`` accepts and that has arrived
        so far. To show that something was pushed once, or not at all, cause a later event
        and ``wait_for`` it first: the server pushes in order and the socket delivers in
        order, so what has not arrived before it never will."""
        if drone_id not in self._drone_ids:
            raise ValueError(f"this listener does not listen for {drone_id}")
        return tuple(
            self._mailbox.arrived(
                lambda e: e.name == name and e.is_about(drone_id) and where(e.data),
                description=f"{name} of {drone_id}",
            )
        )

    def wait_for_command_end(self, sent: Command, *, timeout: float | None = None) -> Command:
        """The command as the first ``command.updated`` with a final status pushed it: the
        test asserts which one. (A reply that comes after ``TIMED_OUT`` is a later event.)"""

        def ended(data: Mapping[str, Any]) -> bool:
            return data.get("id") == sent.id and data.get("status") in FINAL_COMMAND_STATUSES

        event = self.wait_for(
            COMMAND_UPDATED,
            sent.drone_id,
            ended,
            description=f"the end of {sent.type} {sent.id} ({COMMAND_UPDATED})",
            timeout=timeout,
        )
        return Command.model_validate(event.data)

    def close(self) -> None:
        """Disconnect. Raises if events were lost, even when no wait noticed."""
        self._closing = True
        self._client.disconnect()
        if problem := self._mailbox.problem:
            raise EventListenerError(self._redact(f"the event listener lost events: {problem}"))

    def _receive(self, name: str, data: object = None) -> None:
        """On the client's thread. Anything unexpected fails the listener rather than that
        thread, where nobody would see it."""
        try:
            if not isinstance(data, dict):
                return
            drone_id = data.get("drone_id")
            if drone_id in self._drone_ids:
                self._mailbox.put(Event(name, str(drone_id), data))
            elif drone_id is None and data.get("namespace") in self._namespaces:
                self._mailbox.put(Event(name, "", data))
        except Exception as exc:
            self._mailbox.fail(f"handling {name} failed: {type(exc).__name__}")

    def _disconnected(self, *reason: object) -> None:
        if not self._closing:
            why = ", ".join(str(r) for r in reason) or "no reason given"
            self._mailbox.fail(f"the socket was disconnected ({why})")
