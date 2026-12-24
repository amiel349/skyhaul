"""Unit tests of the realtime rules (#29, #83): the rooms a socket joins, the room of every
event (from its name and the namespace in its trusted payload), events without a room
dropped, the sweep's stale-session rule, and the API's own command status changes pushed as
``command.updated``."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import Any

import pytest
from flask import Flask
from skyhaul_api.commands import service
from skyhaul_api.commands.publisher import Outcome
from skyhaul_api.openapi import SPEC_OPTIONS
from skyhaul_api.realtime.fanout import EventFanout
from skyhaul_api.realtime.rooms import ALL_ROOM, EVENT_ROOMS, rooms_for, route
from skyhaul_api.realtime.socket import (
    SessionRegistry,
    SocketSession,
    init_socketio,
    moved_sids,
    stale_sids,
)
from skyhaul_api.tenancy import STAFF_ROLES, Principal
from skyhaul_fleet_core.clock import SystemClock
from skyhaul_fleet_core.models import Command, CommandStatus, Role, User
from sqlalchemy.orm import sessionmaker

COMMAND_ROOMS = ("role:dispatcher", "role:admin")


def principal(role: Role, namespace: str | None = None) -> Principal:
    return Principal(User(id=uuid.uuid4(), role=role), namespace)


@pytest.mark.parametrize("role", sorted(STAFF_ROLES))
def test_every_staff_role_joins_all_and_its_own_role_room_only(role: Role) -> None:
    assert rooms_for(principal(role)) == [ALL_ROOM, f"role:{role.value}"]


def test_an_admin_with_a_sandbox_also_joins_its_namespace_room() -> None:
    # #111: their own sandbox's events reach them there, and only there.
    assert rooms_for(principal(Role.ADMIN, "sba")) == [ALL_ROOM, "role:admin", "ns:sba"]


def test_a_visitor_joins_only_their_namespace_room_and_without_one_is_refused() -> None:
    assert rooms_for(principal(Role.VISITOR, "sba")) == ["ns:sba"]
    assert rooms_for(principal(Role.VISITOR)) is None


def test_every_socket_event_the_api_declares_has_a_room_rule(contract: dict[str, Any]) -> None:
    # A new server event (in openapi.py and the contract) fails here until it has a rule.
    declared = set(SPEC_OPTIONS["x-socketio"]["server_events"])
    assert declared == set(contract["x-socketio"]["server_events"])
    assert set(EVENT_ROOMS) == declared


@pytest.mark.parametrize(
    ("event", "data", "rooms"),
    [
        ("drone.state", {"drone_id": "u-d001"}, ("ns:u", ALL_ROOM)),
        ("alert.raised", {"drone_id": "u-d001"}, ("ns:u", ALL_ROOM)),
        ("alert.updated", {"drone_id": "u-d002"}, ("ns:u", ALL_ROOM)),
        ("mission.updated", {"drone_id": "u-d001"}, ("ns:u", ALL_ROOM)),
        ("alert.removed", {"ids": ["x"], "namespace": "u"}, ("ns:u", ALL_ROOM)),
        ("command.updated", {"drone_id": "u-d001"}, ("ns:u", *COMMAND_ROOMS)),
        # A sandbox's events (sb prefix) reach its own room only, never staff rooms (#111).
        ("drone.state", {"drone_id": "sba-d001"}, ("ns:sba",)),
        ("alert.raised", {"drone_id": "sba-d001"}, ("ns:sba",)),
        ("mission.updated", {"drone_id": "sba-d001"}, ("ns:sba",)),
        ("alert.removed", {"ids": ["x"], "namespace": "sba"}, ("ns:sba",)),
        ("command.updated", {"drone_id": "sba-d001"}, ("ns:sba",)),
        ("sandbox.updated", {"namespace": "sba"}, ("ns:sba",)),
    ],
)
def test_the_room_comes_from_the_event_name_and_the_namespace_of_its_drone(
    event: str, data: dict[str, Any], rooms: tuple[str, ...]
) -> None:
    payload = {**data, "room": "ns:other", "to": "role:viewer"}  # never read
    assert route(json.dumps({"event": event, "data": payload})) == (event, payload, rooms)


def test_no_viewer_room_ever_gets_command_updated() -> None:
    routed = route(json.dumps({"event": "command.updated", "data": {"drone_id": "u-d001"}}))
    assert routed is not None
    assert not set(rooms_for(principal(Role.VIEWER)) or []) & set(routed[2])


@pytest.mark.parametrize(
    "raw",
    [
        b"\xff",
        "not json",
        json.dumps(["event", "data"]),
        json.dumps({"event": "join", "data": {"drone_id": "u-d001"}}),
        json.dumps({"event": "drone.state"}),
        json.dumps({"event": "drone.state", "data": [], "room": "role:admin"}),
        json.dumps({"event": "drone.state", "data": "text"}),
        json.dumps({"event": 1, "data": {}}),
        # No room can be derived: never broadcast.
        json.dumps({"event": "drone.state", "data": {}}),
        json.dumps({"event": "drone.state", "data": {"drone_id": 7}}),
        json.dumps({"event": "drone.state", "data": {"drone_id": "Sba-d001"}}),
        json.dumps({"event": "drone.state", "data": {"drone_id": "-d001"}}),
        json.dumps({"event": "drone.state", "data": {"drone_id": f"{'a' * 17}-d001"}}),
        json.dumps({"event": "command.updated", "data": {"namespace": "sba"}}),
        json.dumps({"event": "alert.removed", "data": {"ids": ["x"]}}),
        json.dumps({"event": "alert.removed", "data": {"ids": ["x"], "drone_id": "sba-d001"}}),
        json.dumps({"event": "alert.removed", "data": {"ids": ["x"], "namespace": "sba-d001"}}),
        json.dumps({"event": "alert.removed", "data": {"ids": ["x"], "namespace": None}}),
    ],
)
def test_malformed_unknown_or_roomless_events_are_dropped_and_logged(
    raw: Any, caplog: pytest.LogCaptureFixture
) -> None:
    emitted: list[Any] = []
    fanout = EventFanout("redis://127.0.0.1:1/0", lambda *args: emitted.append(args))
    with caplog.at_level(logging.WARNING, logger="skyhaul_api.realtime.rooms"):
        assert fanout.handle(raw) is False
    assert emitted == []
    assert [r.message for r in caplog.records if r.message.startswith("dropped")]


def test_the_sweep_picks_expired_and_inactive_sessions() -> None:
    now = datetime.now(UTC)
    active, disabled = uuid.uuid4(), uuid.uuid4()
    sessions = {
        "ok": SocketSession(active, now + timedelta(minutes=5)),
        "expired": SocketSession(active, now - timedelta(seconds=1)),
        "disabled": SocketSession(disabled, now + timedelta(minutes=5)),
    }
    assert sorted(stale_sids(sessions, {active}, now)) == ["disabled", "expired"]


def test_the_registry_finds_every_socket_of_one_user() -> None:
    registry, later = SessionRegistry(), datetime.now(UTC) + timedelta(minutes=5)
    visitor, other = uuid.uuid4(), uuid.uuid4()
    registry.add("a", SocketSession(visitor, later))
    registry.add("b", SocketSession(other, later))
    registry.add("c", SocketSession(visitor, later))
    assert sorted(registry.sessions_of(visitor)) == ["a", "c"]


def test_only_admin_sockets_of_a_changed_sandbox_are_moved() -> None:
    """#111: an admin's socket follows their new namespace (moved, not disconnected); a run
    that ended leaves it where it is; visitor sockets follow the stale rule instead."""
    later = datetime.now(UTC) + timedelta(minutes=5)
    admin, steady, visitor = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    sessions = {
        "moved": SocketSession(admin, later, False, "sbold"),
        "first": SocketSession(admin, later),
        "same": SocketSession(steady, later, False, "sbsame"),
        "ended": SocketSession(uuid.uuid4(), later, False, "sbended"),
        "visitor": SocketSession(visitor, later, True, "sbvisit"),
    }
    live = {admin: "sbnew", steady: "sbsame", visitor: "sbnext"}
    assert sorted(moved_sids(sessions, live)) == [("first", "sbnew"), ("moved", "sbnew")]


class FakeSession:
    def commit(self) -> None:
        pass

    def refresh(self, _row: object) -> None:
        pass


def command_row() -> Command:
    return Command(
        id=uuid.uuid4(),
        drone_id="u-d001",
        type="ARM",
        payload={},
        correlation_id=uuid.uuid4(),
        status=CommandStatus.PENDING,
        requested_by=uuid.uuid4(),
        late=False,
        created_at=datetime.now(UTC),
    )


@pytest.mark.parametrize(
    ("outcome", "moved", "pushes"),
    [(Outcome.CONFIRMED, True, 1), (Outcome.UNREACHABLE, True, 1), (Outcome.CONFIRMED, False, 0)],
    ids=["sent", "failed", "reply-overtook"],
)
def test_settle_pushes_command_updated_when_the_status_changed(
    monkeypatch: pytest.MonkeyPatch, outcome: Outcome, moved: bool, pushes: int
) -> None:
    pushed: list[tuple[str, dict[str, Any]]] = []
    targets: list[CommandStatus] = []

    def cas(_session: Any, _model: Any, _id: Any, target: CommandStatus, **_: Any) -> bool:
        targets.append(target)
        return moved

    monkeypatch.setattr(service, "cas_update", cas)
    monkeypatch.setattr(service.events, "push", lambda event, data: pushed.append((event, data)))
    command = command_row()
    service.settle(FakeSession(), command, outcome)  # type: ignore[arg-type]

    expected = CommandStatus.SENT if outcome is Outcome.CONFIRMED else CommandStatus.FAILED
    assert targets == [expected]
    assert [event for event, _ in pushed] == ["command.updated"] * pushes
    if pushes:
        assert pushed[0][1]["id"] == str(command.id)


@pytest.mark.parametrize(
    ("origin", "forwarded_proto", "accepted"),
    [
        ("http://demo.example", None, True),  # the E2E stack: http end to end
        ("https://demo.example", "https", True),  # the demo: nginx says the edge was https
        ("https://demo.example", None, False),  # the rehearsal's bug: the live map stayed empty
        ("https://other.example", "https", False),  # another site is never accepted
    ],
)
def test_the_socket_handshake_accepts_the_pages_own_origin_with_the_scheme_nginx_sends(
    origin: str, forwarded_proto: str | None, accepted: bool
) -> None:
    """Behind Cloudflare the browser's origin is https while nginx is reached over http; nginx
    sends X-Forwarded-Proto from its own variable on the demo host only (ADR 0027). Engine.io's
    default origin check, which init_socketio relies on, must then accept the https origin."""
    app = Flask(__name__)
    init_socketio(app, sessionmaker(), "j" * 32, SessionRegistry(), SystemClock())
    headers = {"Origin": origin} | (
        {"X-Forwarded-Proto": forwarded_proto} if forwarded_proto else {}
    )

    answer = app.test_client().get(
        "/socket.io/?EIO=4&transport=polling", base_url="http://demo.example", headers=headers
    )

    assert (answer.status_code == HTTPStatus.OK) is accepted
