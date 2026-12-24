"""The live events the API pushes on Socket.IO (``/fleet``), as one actor receives them.

For what is pushed and has no UI to ``expect``, or in an API test. An actor hears of every
drone its role may see, other tests' drones included, so a listener is opened for named
drones and drops everything else before it is buffered: another test's traffic can neither
match a wait nor fill the buffer.

``connect`` returns once the server has put the socket in its rooms, so a listener opened
before an action misses nothing the action causes. It never reconnects: what was pushed while
it was away would be lost, so a disconnect fails the waits, and the test at teardown, unless
the test said the server may end it (``allow_disconnect``: the expiry sweep, a restart).

Each event it hears is checked against the contract; one that breaks it fails the waits and the
close with a ``ContractError``.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Final, Protocol

import engineio
import socketio
import websocket

from tests.client.contract import ApiContract, ContractError, api_contract
from tests.client.events.mailbox import Mailbox, MailboxBrokenError
from tests.client.framework_log import FrameworkLog
from tests.client.models import FINAL_COMMAND_STATUSES, Command
from tests.client.transport import TokenSource

NAMESPACE: Final = "/fleet"
SANDBOX_PREFIX: Final = "sb"
"""Every sandbox namespace starts with it (the contract's ``SandboxNamespace``)."""
COMMAND_UPDATED: Final = "command.updated"
CAPACITY: Final = 2000
"""A drone pushes its state about once a second, so this is many minutes of a few drones."""
CLOSE_WAIT_S: Final = 0.2
"""How long a closing socket waits for the server's close frame."""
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
        auth: Mapping[str, str] | None,
        namespaces: list[str],
        transports: list[str],
        wait_timeout: float,
    ) -> None: ...

    def emit(self, event: str, data: object, namespace: str) -> object: ...

    def disconnect(self) -> None: ...


class _QuickClose(websocket.WebSocket):
    """The client's reading thread and ``close`` read the same socket. When the thread takes the
    server's close frame, ``close`` waits for it in vain, 3 s by default. Nothing needs the
    frame: a listener has heard all it waits for before it closes."""

    def close(
        self, status: int = 1000, reason: str | bytes = b"", timeout: float | None = CLOSE_WAIT_S
    ) -> None:
        super().close(status, reason, timeout)


class _InOrderEngine(engineio.Client):  # type: ignore[misc]  # no type information
    """The library handles each message in a thread of its own, so a small event can overtake a
    big one. This handles them one by one, in the thread that reads the socket: a handler must
    be quick, because nothing is read while it runs."""

    def _trigger_event(self, event: str, *args: Any, **kwargs: Any) -> Any:
        return super()._trigger_event(event, *args, **{**kwargs, "run_async": False})

    def disconnect(self, abort: bool = False, reason: Any = None) -> None:
        # When the server disconnects, this runs in the reading thread, which cannot wait for
        # itself to end. ``abort`` skips that wait.
        in_reading_thread = threading.current_thread() is self.read_loop_task
        super().disconnect(abort=abort or in_reading_thread, reason=reason)


class _InOrderClient(socketio.Client):  # type: ignore[misc]  # no type information
    def _engineio_client_class(self) -> type[engineio.Client]:
        return _InOrderEngine


def new_socket_client() -> SocketClient:
    # No reconnection (see above), and no signal handler of its own inside pytest.
    client: SocketClient = _InOrderClient(
        reconnection=False,
        handle_sigint=False,
        websocket_extra_options={"class_": _QuickClose},
    )
    return client


def refusal(
    client: SocketClient,
    url: str,
    auth: Mapping[str, str] | None,
    *,
    connect_timeout: float,
    redact: Callable[[str], str],
) -> str:
    """The reason the server gave (``connect_error``) for refusing a connect with ``auth``.
    Raises if the server let the socket in."""
    errors: list[object] = []
    client.on("connect_error", errors.append, namespace=NAMESPACE)
    try:
        client.connect(
            url,
            auth=auth,
            namespaces=[NAMESPACE],
            transports=["websocket"],
            wait_timeout=connect_timeout,
        )
    except Exception:  # the refusal: what the server said is in ``errors``
        client.disconnect()
    else:
        client.disconnect()
        raise EventListenerError(redact("the server let the socket in"))
    if not errors or not isinstance(errors[0], Mapping):
        raise EventListenerError(redact(f"the refusal gave no reason: {errors}"))
    return str(errors[0].get("message", ""))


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
        every_sandbox: bool = False,
        contract: ApiContract | None = None,
    ) -> None:
        """``every_sandbox`` also hears every drone and event of a sandbox namespace: for an
        owner whose sandbox does not exist yet, and the server must route only their own."""
        self._client = client
        self._url = url
        self._token = token
        self._drone_ids = frozenset(drone_ids)
        self._every_sandbox = every_sandbox
        if not self._drone_ids and not every_sandbox:
            raise ValueError("name the drones to listen for: a listener hears only its own")
        self._namespaces = frozenset(namespace_of(drone_id) for drone_id in self._drone_ids)
        self._log = log
        self._redact = redact
        self._timeout = timeout
        self._connect_timeout = connect_timeout
        self._mailbox: Mailbox[Event] = Mailbox(
            capacity=capacity, redact=redact, summarize=Event.summary
        )
        self._contract = contract or api_contract()
        self._broke_contract: ContractError | None = None
        self._closing = False
        self._may_disconnect = False
        self._ended = threading.Event()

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
        if not self._hears(drone_id):
            raise ValueError(f"this listener does not listen for {drone_id}")
        with self._contract_first():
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
        if not self._hears(drone_id):
            raise ValueError(f"this listener does not listen for {drone_id}")
        with self._contract_first():
            return tuple(
                self._mailbox.arrived(
                    lambda e: e.name == name and e.is_about(drone_id) and where(e.data),
                    description=f"{name} of {drone_id}",
                )
            )

    def received(self, name: str) -> tuple[Event, ...]:
        """Every ``name`` event this listener kept so far, whatever its drone, in order of
        arrival: with ``every_sandbox``, what the server sent of any sandbox. Count after a
        fence, as with ``arrived``."""
        with self._contract_first():
            return tuple(self._mailbox.arrived(lambda e: e.name == name, description=name))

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

    def emit(self, name: str, data: object) -> None:
        """An event sent by the client: what the server must ignore (it takes none)."""
        self._client.emit(name, data, namespace=NAMESPACE)

    def allow_disconnect(self) -> None:
        """From now on the server may end this socket (the expiry sweep, a restart): that
        fails no wait and not the close, and ``wait_disconnected`` sees it."""
        self._may_disconnect = True

    def wait_disconnected(self, timeout: float | None = None) -> None:
        """Returns once the socket has been disconnected, or raises after the event timeout."""
        if not self._ended.wait(self._timeout if timeout is None else timeout):
            raise EventListenerError(self._redact("the socket was never disconnected"))

    @property
    def connected(self) -> bool:
        """Until the server or ``close`` ends the socket."""
        return not self._ended.is_set()

    def close(self) -> None:
        """Disconnect. Raises if events were lost, even when no wait noticed."""
        self._closing = True
        self._client.disconnect()
        if self._broke_contract:
            raise self._broke_contract
        if problem := self._mailbox.problem:
            raise EventListenerError(self._redact(f"the event listener lost events: {problem}"))

    @contextmanager
    def _contract_first(self) -> Iterator[None]:
        """An event that broke the contract is the failure, not the mailbox it broke."""
        try:
            yield
        except MailboxBrokenError:
            if self._broke_contract:
                raise self._broke_contract from None
            raise

    def _hears(self, drone_id: str) -> bool:
        if drone_id in self._drone_ids:
            return True
        return self._every_sandbox and namespace_of(drone_id).startswith(SANDBOX_PREFIX)

    def _hears_namespace(self, namespace: object) -> bool:
        if namespace in self._namespaces:
            return True
        return (
            self._every_sandbox
            and isinstance(namespace, str)
            and namespace.startswith(SANDBOX_PREFIX)
        )

    def _receive(self, name: str, data: object = None) -> None:
        """On the client's thread. Anything unexpected fails the listener rather than that
        thread, where nobody would see it."""
        try:
            if not isinstance(data, dict):
                return
            drone_id = data.get("drone_id")
            if isinstance(drone_id, str) and self._hears(drone_id):
                event = Event(name, drone_id, data)
            elif drone_id is None and self._hears_namespace(data.get("namespace")):
                event = Event(name, "", data)
            else:
                return
            self._contract.check_event(name, data)
            self._mailbox.put(event)
        except ContractError as broken:
            self._broke_contract = self._broke_contract or broken
            self._mailbox.fail(str(broken))
        except Exception as exc:
            self._mailbox.fail(f"handling {name} failed: {type(exc).__name__}")

    def _disconnected(self, *reason: object) -> None:
        self._ended.set()
        if not self._closing and not self._may_disconnect:
            why = ", ".join(str(r) for r in reason) or "no reason given"
            self._mailbox.fail(f"the socket was disconnected ({why})")
