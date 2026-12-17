"""Socket.IO ``/fleet`` against a served API app, real Postgres and Redis (#29, #83): auth
refusal, server-assigned rooms (``all`` and ``role:<role>`` for staff, ``ns:<namespace>`` for
a visitor), client events ignored, the expiry sweep, and events from the Redis ``events``
channel reaching only their rooms. The clients are real python-socketio clients over
WebSocket.

Nothing here sleeps or polls. To prove that an event did not arrive, a test pushes a fence
event after it and waits for the fence: the fan-out is one thread reading one channel in
order, and each socket delivers in order, so whatever was pushed before the fence and has
not arrived with it never will.

A visitor's namespace is the one of their live ``sandboxes`` row (``visitor_namespace``), so
the tests write those rows. Restart and the connect race (#83) drive the real sandbox manager
with a fake simulator.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import redis
import socketio
from api_support.skyhaul_client import SkyhaulClient
from flask import Flask
from skyhaul_api import create_app
from skyhaul_api.auth.tokens import TOKEN_TTL, issue_token
from skyhaul_api.commands.routes import PUBLISHER_KEY
from skyhaul_api.realtime import FANOUT_KEY, SWEEP_KEY, stop_realtime
from skyhaul_api.realtime.socket import NAMESPACE, SessionRegistry, SocketSession
from skyhaul_api.sandbox import area as geo
from skyhaul_api.tenancy import STAFF_ROLES
from skyhaul_fleet_core.clock import FakeClock
from skyhaul_fleet_core.keys import EVENTS_CHANNEL
from skyhaul_fleet_core.models import Role, Sandbox, SandboxState, User
from sqlalchemy import create_engine, insert, update
from sqlalchemy.orm import Session
from stack_support import Stack
from werkzeug.serving import BaseWSGIServer, make_server

from .conftest import switch_on_sandboxes

pytestmark = pytest.mark.integration

SWEEP_S = 3600  # the test calls the sweep itself; the thread never gets a turn
DELIVERY_S = 5.0
STAFF_NS = "rt"
ALL_EVENTS = (
    "drone.state",
    "alert.raised",
    "alert.updated",
    "alert.removed",
    "mission.updated",
    "command.updated",
)
FLEET_EVENTS = set(ALL_EVENTS) - {"command.updated"}


@dataclass
class Served:
    app: Flask
    url: str
    secret: str = field(repr=False)
    clock: FakeClock  # moves only when a test advances it, and never back: not real time


@pytest.fixture(scope="module")
def served(stack: Stack) -> Iterator[Served]:
    config = stack.config(socket_sweep_s=SWEEP_S)
    clock = FakeClock(wall_start=datetime.now(UTC))
    app = create_app(config, clock=clock)
    server: BaseWSGIServer = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, name="test-server", daemon=True)
    thread.start()
    assert app.extensions[FANOUT_KEY].wait_subscribed(10), "the fan-out never subscribed"
    yield Served(app, f"http://127.0.0.1:{server.server_port}", config.jwt_secret, clock)
    server.shutdown()
    stop_realtime(app)
    app.extensions[PUBLISHER_KEY].stop()


@pytest.fixture
def give_sandbox(db_session: Session) -> Callable[[User], str]:
    """A RUNNING sandbox row for the visitor; returns its namespace."""

    def give(user: User) -> str:
        sandbox = Sandbox(
            user_id=user.id,
            namespace=geo.new_namespace(),
            state=SandboxState.RUNNING,
            drone_count=1,
            options={"positions": [], "patrols": False},
        )
        db_session.add(sandbox)
        db_session.commit()
        return sandbox.namespace

    return give


@dataclass(eq=False)  # hashable by identity: fence() keys on listeners
class Listener:
    client: socketio.Client
    received: list[tuple[str, Any]] = field(default_factory=list)
    disconnected: threading.Event = field(default_factory=threading.Event)
    arrived: threading.Condition = field(default_factory=threading.Condition)

    def record(self, event: str, data: Any) -> None:
        with self.arrived:
            self.received.append((event, data))
            self.arrived.notify_all()

    def wait_marker(self, marker: str) -> None:
        with self.arrived:
            if not self.arrived.wait_for(lambda: bool(self._seen(marker)), DELIVERY_S):
                raise AssertionError(f"timed out waiting for {marker}")

    def seen(self, marker: str) -> list[str]:
        """Names of the events carrying ``marker``, in arrival order."""
        with self.arrived:
            return self._seen(marker)

    def names(self) -> set[str]:
        with self.arrived:
            return {name for name, _ in self.received}

    def _seen(self, marker: str) -> list[str]:
        return [n for n, d in self.received if isinstance(d, dict) and d.get("marker") == marker]


def listen(url: str, auth: Any, query: str = "") -> Listener:
    """A connected client recording every server event. Raises on a refused connect."""
    client = socketio.Client(reconnection=False)
    listener = Listener(client)
    client.on("*", listener.record, namespace=NAMESPACE)

    @client.on("disconnect", namespace=NAMESPACE)
    def on_disconnect(*_: Any) -> None:
        listener.disconnected.set()

    client.connect(
        url + query, namespaces=[NAMESPACE], auth=auth, transports=["websocket"], wait_timeout=5
    )
    return listener


def refusal(url: str, auth: Any, query: str = "") -> str:
    """The connect_error message of a refused connect."""
    client = socketio.Client(reconnection=False)
    errors: list[Any] = []
    client.on("connect_error", errors.append, namespace=NAMESPACE)
    with pytest.raises(socketio.exceptions.ConnectionError):
        client.connect(
            url + query, namespaces=[NAMESPACE], auth=auth, transports=["websocket"], wait_timeout=5
        )
    client.disconnect()
    assert errors, "no connect_error received"
    message: str = errors[0]["message"]
    return message


def token(served: Served, user: User, *, ttl: timedelta = TOKEN_TTL) -> str:
    issued = datetime.now(UTC) - TOKEN_TTL + ttl
    return issue_token(user.id, user.role.value, served.secret, now=issued)


def push(stack: Stack, event: str, data: dict[str, Any]) -> None:
    client = redis.Redis.from_url(stack.redis_url)
    client.publish(EVENTS_CHANNEL, json.dumps({"event": event, "data": data}))
    client.close()


def event_data(event: str, namespace: str, marker: str) -> dict[str, Any]:
    """A payload the fan-out can route: ``alert.removed`` and ``sandbox.updated`` name their
    namespace, the rest a drone of it."""
    named = event in ("alert.removed", "sandbox.updated")
    where = {"namespace": namespace} if named else {"drone_id": f"{namespace}-d001"}
    return {"marker": marker, "event": event, **where}


def push_all(stack: Stack, namespace: str, marker: str) -> None:
    for event in ALL_EVENTS:
        push(stack, event, event_data(event, namespace, marker))


def fence(stack: Stack, listeners: dict[Listener, str]) -> None:
    """Push one ``drone.state`` per namespace and wait until each listener got theirs: every
    event pushed earlier has then arrived or never will."""
    marker = f"fence-{time.monotonic_ns()}"
    for namespace in set(listeners.values()):
        push(stack, "drone.state", event_data("drone.state", namespace, marker))
    for listener in listeners:
        listener.wait_marker(marker)


def marker() -> str:
    return f"m-{time.monotonic_ns()}"


@pytest.mark.parametrize(
    ("auth", "query", "reason"),
    [
        (None, "", "unauthorized"),
        ({"token": "not-a-jwt"}, "", "unauthorized"),
        ("expired", "", "token_expired"),
        (None, "?token=VALID", "unauthorized"),
        ("valid", "?token=VALID", "unauthorized"),
    ],
    ids=["no-token", "invalid", "expired", "query-only", "query-and-auth"],
)
def test_connect_is_refused_without_a_valid_auth_token(
    served: Served,
    make_user: Callable[[Role], User],
    auth: Any,
    query: str,
    reason: str,
) -> None:
    user = make_user(Role.ADMIN)
    valid = token(served, user)
    if auth == "expired":
        auth = {"token": token(served, user, ttl=timedelta(seconds=-5))}
    elif auth == "valid":
        auth = {"token": valid}
    assert refusal(served.url, auth, query.replace("VALID", valid)) == reason


def test_a_disabled_user_cannot_connect(
    served: Served, make_user: Callable[[Role], User], db_session: Session
) -> None:
    user = make_user(Role.DISPATCHER)
    db_session.execute(update(User).where(User.id == user.id).values(is_active=False))
    db_session.commit()
    assert refusal(served.url, {"token": token(served, user)}) == "unauthorized"


def test_a_visitor_without_a_sandbox_is_refused_with_sandbox_required(
    served: Served, make_user: Callable[[Role], User]
) -> None:
    visitor = make_user(Role.VISITOR)
    assert refusal(served.url, {"token": token(served, visitor)}) == "sandbox_required"


def test_a_sandbox_reaches_only_its_owner_and_staff_get_the_fleet_outside_sandboxes(
    served: Served,
    stack: Stack,
    make_user: Callable[[Role], User],
    give_sandbox: Callable[[User], str],
) -> None:
    """#111: no staff socket gets another user's sandbox events (sandbox.updated and
    alert.removed included); an admin gets their own sandbox's in its room."""
    visitor_a, visitor_b, admin_user = (
        make_user(r) for r in (Role.VISITOR, Role.VISITOR, Role.ADMIN)
    )
    ns_a, ns_b, ns_c = give_sandbox(visitor_a), give_sandbox(visitor_b), give_sandbox(admin_user)
    a = listen(served.url, {"token": token(served, visitor_a)})
    b = listen(served.url, {"token": token(served, visitor_b)})
    admin = listen(served.url, {"token": token(served, admin_user)})
    dispatcher = listen(served.url, {"token": token(served, make_user(Role.DISPATCHER))})
    viewer = listen(served.url, {"token": token(served, make_user(Role.VIEWER))})
    of = {namespace: marker() for namespace in (ns_a, ns_b, ns_c, STAFF_NS)}

    for namespace, sent in of.items():
        push_all(stack, namespace, sent)
        push(stack, "sandbox.updated", event_data("sandbox.updated", namespace, sent))
    fence(stack, {a: ns_a, b: ns_b, admin: STAFF_NS, dispatcher: STAFF_NS, viewer: STAFF_NS})

    events = sorted((*ALL_EVENTS, "sandbox.updated"))
    # Each sandbox owner: every event of their own namespace (command replies too).
    assert sorted(a.seen(of[ns_a])) == events
    assert sorted(b.seen(of[ns_b])) == events
    assert sorted(admin.seen(of[ns_c])) == events
    # Staff: the fleet outside the sandboxes, command replies to dispatchers and admins only.
    assert sorted(admin.seen(of[STAFF_NS])) == events
    assert sorted(dispatcher.seen(of[STAFF_NS])) == events
    assert set(viewer.seen(of[STAFF_NS])) == FLEET_EVENTS | {"sandbox.updated"}
    # Nobody gets a sandbox that is not their own, nor visitors the fleet.
    for listener, own in ((a, ns_a), (b, ns_b), (admin, ns_c), (dispatcher, None), (viewer, None)):
        for namespace in (ns_a, ns_b, ns_c):
            if namespace != own:
                assert listener.seen(of[namespace]) == [], (own, namespace)
    assert a.seen(of[STAFF_NS]) == b.seen(of[STAFF_NS]) == []
    for listener in (a, b, admin, dispatcher, viewer):
        listener.client.disconnect()


def test_events_reach_rooms_by_role_and_commands_only_dispatchers_and_admins(
    served: Served, stack: Stack, make_user: Callable[[Role], User]
) -> None:
    listeners = {
        role: listen(served.url, {"token": token(served, make_user(role))}) for role in STAFF_ROLES
    }
    sent = marker()
    push_all(stack, STAFF_NS, sent)
    fence(stack, dict.fromkeys(listeners.values(), STAFF_NS))

    assert set(listeners[Role.VIEWER].seen(sent)) == FLEET_EVENTS
    assert sorted(listeners[Role.DISPATCHER].seen(sent)) == sorted(ALL_EVENTS)
    assert sorted(listeners[Role.ADMIN].seen(sent)) == sorted(ALL_EVENTS)
    # The payload is passed through as is (the REST shape the producer wrote).
    first = next(d for n, d in listeners[Role.VIEWER].received if n == "alert.raised")
    assert first == event_data("alert.raised", STAFF_NS, sent)
    for listener in listeners.values():
        listener.client.disconnect()


def test_client_events_are_ignored_and_a_viewer_cannot_join_the_command_rooms(
    served: Served, stack: Stack, make_user: Callable[[Role], User]
) -> None:
    viewer = listen(served.url, {"token": token(served, make_user(Role.VIEWER))})
    for room in ("role:dispatcher", "role:admin", "ns:sbother"):
        viewer.client.emit("join", {"room": room}, namespace=NAMESPACE)
        viewer.client.emit("join_room", room, namespace=NAMESPACE)
        viewer.client.emit("enter_room", room, namespace=NAMESPACE)
    viewer.client.emit("command.updated", {"forged": True}, namespace=NAMESPACE)
    # A payload naming a room does not redirect the emit either.
    sent = marker()
    command = {**event_data("command.updated", STAFF_NS, sent), "room": "all", "to": "all"}
    push(stack, "command.updated", command)
    push(stack, "drone.state", event_data("drone.state", STAFF_NS, sent))
    fence(stack, {viewer: STAFF_NS})
    assert viewer.seen(sent) == ["drone.state"]
    assert "command.updated" not in viewer.names()
    assert viewer.client.connected  # the server ignored the events, it did not crash
    viewer.client.disconnect()


def test_the_sweep_disconnects_expired_tokens_and_disabled_users(
    served: Served, make_user: Callable[[Role], User], db_session: Session
) -> None:
    short = listen(
        served.url, {"token": token(served, make_user(Role.VIEWER), ttl=timedelta(seconds=2))}
    )
    short_expires = datetime.now(UTC) + timedelta(seconds=2)
    disabled_user = make_user(Role.DISPATCHER)
    disabled = listen(served.url, {"token": token(served, disabled_user)})
    steady = listen(served.url, {"token": token(served, make_user(Role.VIEWER))})

    db_session.execute(update(User).where(User.id == disabled_user.id).values(is_active=False))
    db_session.commit()

    # One sweep, after the short token's expiry: the clock moves, nobody waits for it.
    served.clock.advance(max((short_expires - served.clock.utcnow()).total_seconds(), 0) + 1)
    served.app.extensions[SWEEP_KEY].sweep()
    assert short.disconnected.wait(DELIVERY_S)
    assert disabled.disconnected.wait(DELIVERY_S)
    assert steady.client.connected
    # A reconnect authenticates again.
    assert refusal(served.url, {"token": token(served, disabled_user)}) == "unauthorized"
    steady.client.disconnect()


def test_new_simulation_disconnects_the_visitors_socket_and_it_rejoins_the_new_room(
    served: Served,
    stack: Stack,
    make_user: Callable[[Role], User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real disconnect (#83 helper, #85 caller): a restart ends the socket's room."""
    visitor = make_user(Role.VISITOR)
    with switch_on_sandboxes(served.app, stack, monkeypatch) as on:
        api = SkyhaulClient(served.app, token=token(served, visitor))
        old = api.sandbox.start({"drone_count": 1}).get_json()["namespace"]
        on.settle()
        first = listen(served.url, {"token": token(served, visitor)})

        restarted = api.sandbox.start({"drone_count": 1})
        assert restarted.status_code == 202
        new = restarted.get_json()["namespace"]
        assert first.disconnected.wait(DELIVERY_S), "the restart did not disconnect the socket"
        on.settle()

        second = listen(served.url, {"token": token(served, visitor)})
        of_old, of_new = marker(), marker()
        push_all(stack, old, of_old)
        push_all(stack, new, of_new)
        fence(stack, {second: new})
        assert second.seen(of_new)
        assert second.seen(of_old) == []
        second.client.disconnect()


def test_an_admins_socket_follows_their_own_start_and_restart_without_a_disconnect(
    served: Served,
    stack: Stack,
    make_user: Callable[[Role], User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#111: an admin's socket is moved, never disconnected: from no sandbox room into the
    first one, then into the restart's, and it gets every sandbox.updated of their own runs
    (STARTING included) and nothing of the old room afterwards."""
    admin = make_user(Role.ADMIN)
    with switch_on_sandboxes(served.app, stack, monkeypatch) as on:
        listener = listen(served.url, {"token": token(served, admin)})
        api = SkyhaulClient(served.app, token=token(served, admin))
        first = api.sandbox.start({"drone_count": 1}).get_json()["namespace"]
        on.settle()
        restarted = api.sandbox.start({"drone_count": 1})
        assert restarted.status_code == 202
        second = restarted.get_json()["namespace"]
        on.settle()

        late = marker()
        push_all(stack, first, late)
        # Sandbox events reach only ns:<second>: this times out unless the socket moved there.
        fence(stack, {listener: second})
        assert not listener.disconnected.is_set()
        assert listener.seen(late) == []
        with listener.arrived:
            states = [
                (data["namespace"], data["state"])
                for name, data in listener.received
                if name == "sandbox.updated"
            ]
        assert states == [
            (first, "STARTING"),
            (first, "RUNNING"),
            (first, "STOPPING"),
            (first, "STOPPED"),
            (second, "STARTING"),
            (second, "RUNNING"),
        ]
        listener.client.disconnect()


def test_a_namespace_change_while_the_socket_connects_still_lands_it_in_the_new_room(
    served: Served,
    stack: Stack,
    make_user: Callable[[Role], User],
    give_sandbox: Callable[[User], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The #83 race: the namespace changes after the connect read it, and the restart's
    disconnect finds no registered socket yet. The re-check after registering fixes it."""
    visitor = make_user(Role.VISITOR)
    old, new = give_sandbox(visitor), geo.new_namespace()
    engine = create_engine(stack.database_url)
    real_add = SessionRegistry.add

    def add_then_restart(self: SessionRegistry, sid: str, session: SocketSession) -> None:
        real_add(self, sid, session)
        if session.user_id == visitor.id and session.namespace == old:
            with engine.begin() as connection:  # a New simulation commits right now
                connection.execute(
                    update(Sandbox)
                    .where(Sandbox.namespace == old)
                    .values(state=SandboxState.STOPPED)
                )
                connection.execute(
                    insert(Sandbox).values(
                        id=uuid.uuid4(),
                        user_id=visitor.id,
                        namespace=new,
                        state=SandboxState.RUNNING,
                        drone_count=1,
                        options={},
                    )
                )

    monkeypatch.setattr(SessionRegistry, "add", add_then_restart)
    listener = listen(served.url, {"token": token(served, visitor)})
    of_old, of_new = marker(), marker()
    push_all(stack, old, of_old)
    push_all(stack, new, of_new)
    fence(stack, {listener: new})
    assert sorted(listener.seen(of_new)) == sorted(ALL_EVENTS)
    assert listener.seen(of_old) == []
    listener.client.disconnect()
    engine.dispose()
