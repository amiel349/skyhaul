"""The blocking buffer and the Socket.IO listener over it: filtering, what is kept before a
wait, and how a lost event shows. Only the socket client is a fake."""

from __future__ import annotations

import socket as sockets
import threading
import time
from collections.abc import Callable
from typing import Any
from unittest.mock import Mock

import pytest
from engineio.packet import MESSAGE, Packet

from tests.client.events.listener import (
    NAMESPACE,
    EventListener,
    EventListenerError,
    _InOrderEngine,
    new_socket_client,
    refusal,
)
from tests.client.events.mailbox import Mailbox, MailboxBrokenError
from tests.client.framework_log import FrameworkLog
from tests.client.models import Command, CommandStatus, Drone, GeoPoint
from tests.client.redaction import PLACEHOLDER, Redactor, Secret
from tests.client.transport import StaticToken
from tests.infra.events.hub import Events
from tests.infra.timeouts import Timeouts
from tests.infra.waiting import WaitTimeout

TOKEN = "-".join(["canary", "socket", "token", "8c9d0e"])
MINE, THEIRS = "e1-d901", "e2-d901"


# --- the mailbox ----------------------------------------------------------------------------


def _mailbox(capacity: int = 10, redactor: Redactor | None = None) -> Mailbox[str]:
    return Mailbox(capacity=capacity, redact=(redactor or Redactor()).redact, summarize=str)


def test_what_arrived_before_the_wait_is_found_and_stays() -> None:
    mailbox = _mailbox()
    mailbox.put("one")
    mailbox.put("two")

    found = [mailbox.wait_for(lambda i: i == "one", description="one", timeout=0) for _ in "12"]

    assert found == ["one", "one"]


def test_a_blocked_wait_ends_as_soon_as_its_item_arrives() -> None:
    mailbox = _mailbox()
    sender = threading.Timer(0.05, mailbox.put, ["late"])
    sender.start()

    # Far longer than the item takes: only the notification can end it in time for the
    # test's own timeout.
    found = mailbox.wait_for(lambda i: i == "late", description="late", timeout=20)

    sender.join()
    assert found == "late"


def test_a_timeout_says_what_was_awaited_and_what_arrived_redacted() -> None:
    redactor = Redactor()
    redactor.register(TOKEN)
    mailbox = _mailbox(redactor=redactor)
    mailbox.put(f"something with {TOKEN}")

    with pytest.raises(WaitTimeout) as raised:
        mailbox.wait_for(lambda _: False, description="the impossible", timeout=0.01)

    assert "the impossible" in str(raised.value)
    assert "1 arrived" in str(raised.value)
    assert PLACEHOLDER in str(raised.value)
    assert TOKEN not in str(raised.value)


def test_a_failure_ends_a_blocked_wait_at_once_with_its_reason() -> None:
    mailbox = _mailbox()
    breaker = threading.Timer(0.05, mailbox.fail, ["the source broke"])
    breaker.start()

    with pytest.raises(MailboxBrokenError, match="the source broke"):
        mailbox.wait_for(lambda _: False, description="anything", timeout=20)

    breaker.join()


def test_overflow_is_never_silent() -> None:
    mailbox = _mailbox(capacity=2)
    for item in ("a", "b", "c"):
        mailbox.put(item)

    assert mailbox.wait_for(lambda i: i == "a", description="a", timeout=0) == "a"
    with pytest.raises(MailboxBrokenError, match="overflow"):
        mailbox.wait_for(lambda i: i == "c", description="the dropped one", timeout=20)
    assert mailbox.problem is not None


# --- the listener ---------------------------------------------------------------------------


class FakeSocket:
    def __init__(self, refuses: Exception | None = None, reason: object = None) -> None:
        self.refuses = refuses
        self.reason = reason
        """What a refusal's ``connect_error`` carries, when it carries one."""
        self.handlers: dict[str, Callable[..., None]] = {}
        self.connected_with: dict[str, Any] = {}
        self.emitted: list[tuple[str, object, str]] = []
        self.disconnected = False

    def on(self, event: str, handler: Callable[..., None], namespace: str) -> None:
        assert namespace == "/fleet"
        self.handlers[event] = handler

    def connect(self, url: str, **options: Any) -> None:
        if self.refuses:
            if self.reason is not None:
                self.handlers["connect_error"](self.reason)
            raise self.refuses
        self.connected_with = {"url": url, **options}

    def emit(self, event: str, data: object, namespace: str) -> None:
        self.emitted.append((event, data, namespace))

    def disconnect(self) -> None:
        self.disconnected = True
        if "disconnect" in self.handlers:
            self.handlers["disconnect"]("client disconnect")

    def push(self, name: str, drone_id: str, **data: object) -> None:
        self.handlers["*"](name, {"drone_id": drone_id, **data})


def _listener(
    socket: FakeSocket, capacity: int = 100, *, drones: tuple[str, ...] = (MINE,), **options: Any
) -> EventListener:
    redactor = Redactor()
    redactor.register(TOKEN)
    listener = EventListener(
        socket,
        "http://stack.test",
        StaticToken(Secret(TOKEN)),
        drones,
        log=FrameworkLog(redactor),
        redact=redactor.redact,
        timeout=0.01,
        connect_timeout=1,
        capacity=capacity,
        **options,
    )
    listener.connect()
    return listener


def _any(_: Any) -> bool:
    return True


def test_it_connects_to_the_fleet_namespace_with_the_token_in_the_auth_payload_only() -> None:
    socket = FakeSocket()

    _listener(socket)

    assert socket.connected_with == {
        "url": "http://stack.test",
        "auth": {"token": TOKEN},
        "namespaces": ["/fleet"],
        "transports": ["websocket"],
        "wait_timeout": 1,
    }


def test_a_refused_connection_never_shows_the_token() -> None:
    socket = FakeSocket(refuses=ConnectionError(f"refused {TOKEN}"))

    with pytest.raises(EventListenerError, match="ConnectionError") as raised:
        _listener(socket)

    assert TOKEN not in str(raised.value)
    assert raised.value.__suppress_context__


def test_other_drones_events_are_dropped_before_they_are_buffered() -> None:
    socket = FakeSocket()
    listener = _listener(socket, capacity=1)

    for _ in range(50):
        socket.push("alert.raised", THEIRS, id="theirs")
    socket.handlers["*"]("alert.removed", {"ids": ["x"]})  # names no drone
    socket.handlers["*"]("odd", "not an object")
    socket.push("alert.raised", MINE, id="mine")

    assert listener.wait_for("alert.raised", MINE, _any, description="mine").data["id"] == "mine"
    listener.close()  # no overflow: nothing of theirs took a place


def test_an_event_of_the_drones_namespace_is_heard_and_one_of_another_namespace_is_not() -> None:
    socket = FakeSocket()
    listener = _listener(socket)

    socket.handlers["*"]("alert.removed", {"ids": ["theirs"], "namespace": "e2"})
    socket.handlers["*"]("alert.removed", {"ids": ["mine"], "namespace": "e1"})

    removed = listener.wait_for("alert.removed", MINE, _any, description="mine")
    assert removed.data["ids"] == ["mine"]
    assert [e.data["ids"] for e in listener.arrived("alert.removed", MINE)] == [["mine"]]


def test_what_arrived_is_counted_in_order_and_a_broken_listener_cannot_count() -> None:
    socket = FakeSocket()
    listener = _listener(socket)
    for label in ("first", "second", "first"):
        socket.push("mission.updated", MINE, label=label)

    firsts = listener.arrived("mission.updated", MINE, lambda d: d["label"] == "first")

    assert len(firsts) == 2
    with pytest.raises(ValueError, match="does not listen"):
        listener.arrived("mission.updated", THEIRS)
    socket.handlers["disconnect"]("transport close")
    with pytest.raises(MailboxBrokenError, match="disconnected"):
        listener.arrived("mission.updated", MINE)


def test_another_drones_event_matches_no_wait() -> None:
    socket = FakeSocket()
    listener = _listener(socket)
    socket.push("alert.raised", THEIRS, id="theirs")

    with pytest.raises(WaitTimeout, match="0 arrived"):
        listener.wait_for("alert.raised", MINE, _any, description="mine")
    with pytest.raises(ValueError, match="does not listen"):
        listener.wait_for("alert.raised", THEIRS, _any, description="theirs")


def test_a_listener_must_be_given_its_drones() -> None:
    with pytest.raises(ValueError, match="name the drones"):
        EventListener(
            FakeSocket(),
            "u",
            Mock(),
            [],
            log=Mock(),
            redact=str,
            timeout=1,
            connect_timeout=1,
        )


def _command(status: CommandStatus = CommandStatus.SENT, command_id: str = "c1") -> dict[str, Any]:
    return {
        "id": command_id,
        "drone_id": MINE,
        "type": "ARM",
        "status": status.value,
        "nack_reason": None,
        "correlation_id": "corr",
        "requested_by": "user",
        "mission_id": None,
    }


def test_a_commands_end_is_its_first_final_status_even_if_pushed_before_the_wait() -> None:
    socket = FakeSocket()
    listener = _listener(socket)
    for data in (
        _command(CommandStatus.ACKED, "another"),
        _command(CommandStatus.SENT),
        _command(CommandStatus.TIMED_OUT),
        _command(CommandStatus.ACKED),  # a late reply, after the end
    ):
        socket.handlers["*"]("command.updated", data)

    ended = listener.wait_for_command_end(Command.model_validate(_command()))

    assert (ended.id, ended.status) == ("c1", CommandStatus.TIMED_OUT)


def test_a_command_that_never_ends_fails_with_what_was_heard_of_it() -> None:
    socket = FakeSocket()
    listener = _listener(socket)
    socket.handlers["*"]("command.updated", _command(CommandStatus.SENT))

    with pytest.raises(WaitTimeout, match=r"the end of ARM c1.*\n.*\n.*status=SENT"):
        listener.wait_for_command_end(Command.model_validate(_command()))


def test_a_disconnect_fails_a_wait_and_the_close_at_teardown() -> None:
    socket = FakeSocket()
    listener = _listener(socket)

    socket.handlers["disconnect"]("transport error")

    with pytest.raises(MailboxBrokenError, match="disconnected \\(transport error\\)"):
        listener.wait_for("drone.state", MINE, _any, description="a state")
    with pytest.raises(EventListenerError, match="lost events"):
        listener.close()


def test_closing_it_is_not_a_lost_connection() -> None:
    socket = FakeSocket()

    _listener(socket).close()

    assert socket.disconnected


def test_overflow_fails_the_close_even_if_no_wait_noticed() -> None:
    socket = FakeSocket()
    listener = _listener(socket, capacity=1)
    socket.push("drone.state", MINE)
    socket.push("drone.state", MINE)

    with pytest.raises(EventListenerError, match="overflow"):
        listener.close()


def test_a_client_event_goes_to_the_fleet_namespace() -> None:
    socket = FakeSocket()

    _listener(socket).emit("join", {"room": "role:admin"})

    assert socket.emitted == [("join", {"room": "role:admin"}, "/fleet")]


def test_a_disconnect_the_test_allowed_fails_no_wait_and_not_the_close() -> None:
    socket = FakeSocket()
    listener = _listener(socket)
    socket.push("drone.state", MINE, label="before")
    listener.allow_disconnect()

    socket.handlers["disconnect"]("io server disconnect")

    listener.wait_disconnected()
    assert not listener.connected
    assert len(listener.arrived("drone.state", MINE)) == 1
    listener.close()


def test_a_disconnect_that_never_comes_fails_the_wait_for_it() -> None:
    listener = _listener(FakeSocket())
    listener.allow_disconnect()

    with pytest.raises(EventListenerError, match="never disconnected"):
        listener.wait_disconnected(timeout=0.01)

    assert listener.connected


def test_every_sandbox_hears_any_sandbox_namespace_and_nothing_else() -> None:
    socket = FakeSocket()
    listener = _listener(socket, drones=(), every_sandbox=True)

    socket.push("drone.state", "sbaaaaaaaaaa-d001", label="drone")
    socket.handlers["*"]("sandbox.updated", {"namespace": "sbbbbbbbbbbb", "state": "RUNNING"})
    socket.push("drone.state", MINE, label="fleet")

    assert len(listener.arrived("drone.state", "sbaaaaaaaaaa-d001")) == 1
    assert len(listener.arrived("sandbox.updated", "sbbbbbbbbbbb-d001")) == 1
    with pytest.raises(ValueError, match="does not listen"):
        listener.arrived("drone.state", MINE)


def test_received_is_every_kept_event_of_a_name_in_order_whatever_its_drone() -> None:
    socket = FakeSocket()
    listener = _listener(socket, drones=(), every_sandbox=True)

    socket.handlers["*"]("sandbox.updated", {"namespace": "sbaaaaaaaaaa", "state": "STARTING"})
    socket.push("drone.state", "sbaaaaaaaaaa-d001")
    socket.handlers["*"]("sandbox.updated", {"namespace": "sbbbbbbbbbbb", "state": "RUNNING"})

    updates = [(e.data["namespace"], e.data["state"]) for e in listener.received("sandbox.updated")]
    assert updates == [("sbaaaaaaaaaa", "STARTING"), ("sbbbbbbbbbbb", "RUNNING")]


def _refusal(socket: FakeSocket) -> str:
    redactor = Redactor()
    redactor.register(TOKEN)
    return refusal(
        socket, "http://stack.test", {"token": TOKEN}, connect_timeout=1, redact=redactor.redact
    )


def test_a_refusal_is_the_reason_the_server_gave() -> None:
    socket = FakeSocket(refuses=ConnectionError("refused"), reason={"message": "token_expired"})

    assert _refusal(socket) == "token_expired"
    assert socket.disconnected


def test_a_connect_the_server_accepts_or_refuses_without_a_reason_is_no_refusal() -> None:
    with pytest.raises(EventListenerError, match="let the socket in"):
        _refusal(FakeSocket())
    with pytest.raises(EventListenerError, match="gave no reason"):
        _refusal(FakeSocket(refuses=ConnectionError("refused")))


def test_a_closing_socket_does_not_wait_long_for_a_close_frame_that_never_comes() -> None:
    client: Any = new_socket_client()
    ours, servers = sockets.socketpair()
    with ours, servers:
        connection = client.eio.websocket_extra_options["class_"]()
        connection.sock, connection.connected = ours, True

        started = time.monotonic()
        connection.close()

        assert time.monotonic() - started < 1.5  # 3 s by the library's default
        assert servers.recv(16)  # the server was still told


def test_the_hub_closes_every_listener_and_raises_their_failures_together() -> None:
    sockets = [FakeSocket(), FakeSocket()]
    given = iter(sockets)
    events = Events(
        "http://stack.test",
        log=FrameworkLog(Redactor()),
        redact=str,
        timeouts=Timeouts(),
        new_client=lambda: next(given),
    )
    drone = Drone(id=MINE, name="n", home=GeoPoint(lat=1, lon=2), state=None)
    actor = Mock(token=StaticToken(Secret(TOKEN)))
    events.listen(actor, drone)
    events.listen(actor, drone)
    sockets[0].handlers["disconnect"]("gone")

    with pytest.raises(ExceptionGroup, match="lost"):
        events.close()

    assert all(socket.disconnected for socket in sockets)
    events.close()  # nothing left


def test_events_are_handled_one_by_one_in_the_thread_that_reads_the_socket() -> None:
    """The library handles each message in a thread of its own, so a small event could overtake
    a big one."""
    client: Any = new_socket_client()
    handled: list[tuple[str, int]] = []
    client.on(
        "*", lambda event: handled.append((event, threading.get_ident())), namespace=NAMESPACE
    )

    for event in ("first", "second"):
        client.eio._receive_packet(Packet(MESSAGE, f'2{NAMESPACE},["{event}"]'))

    reading_thread = threading.get_ident()
    assert handled == [("first", reading_thread), ("second", reading_thread)]


def test_a_disconnect_by_the_server_does_not_wait_for_its_own_thread() -> None:
    """The server's disconnect is handled in the reading thread: joining it there would raise."""
    engine: Any = _InOrderEngine()
    engine.state, engine.current_transport, engine.ws = "connected", "websocket", Mock()
    engine.queue = engine.create_queue()
    engine.read_loop_task = threading.current_thread()

    engine.disconnect()

    assert engine.state == "disconnected"
