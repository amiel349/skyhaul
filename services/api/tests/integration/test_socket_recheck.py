"""The #83 race on real Postgres, without a socket: a sandbox changes namespace while a socket
connects, after the connect read the old one and before it registered, so the change's own
disconnect (or an admin's room move) finds nothing to act on. The connect then reads the live
namespace again (``tenancy.live_namespaces``, the query behind ``visitor_namespace``) and
``recheck_namespace`` fixes the registration and the rooms.

These replaced the patch of ``SessionRegistry.add`` in test_realtime.py (phase 3 of
docs/architecture/test-architecture.md). They prove the re-check, not that the connect handler
calls it after registering: the restart tests there change the namespace after the connect, so
they go through ``namespace_changed`` and the sweep."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from skyhaul_api.realtime.rooms import namespace_room
from skyhaul_api.realtime.socket import (
    SANDBOX_REQUIRED,
    SessionRegistry,
    SocketSession,
    recheck_namespace,
)
from skyhaul_api.sandbox import area as geo
from skyhaul_api.tenancy import live_namespaces
from skyhaul_fleet_core.models import Role, Sandbox, SandboxState, User
from socketio.exceptions import ConnectionRefusedError as Refused
from sqlalchemy import update
from sqlalchemy.orm import Session

pytestmark = pytest.mark.integration

SID = "sid-1"
MakeUser = Callable[[Role], User]


class Rooms:
    """What ``recheck_namespace`` asked the socket to leave and join, in order."""

    def __init__(self) -> None:
        self.moves: list[tuple[str, str]] = []

    def join(self, room: str) -> None:
        self.moves.append(("join", room))

    def leave(self, room: str) -> None:
        self.moves.append(("leave", room))


def _sandbox(session: Session, user: User) -> str:
    sandbox = Sandbox(
        user_id=user.id,
        namespace=geo.new_namespace(),
        state=SandboxState.RUNNING,
        drone_count=1,
        options={"positions": [], "patrols": False},
    )
    session.add(sandbox)
    session.commit()
    return sandbox.namespace


def _end(session: Session, namespace: str) -> None:
    session.execute(
        update(Sandbox).where(Sandbox.namespace == namespace).values(state=SandboxState.STOPPED)
    )
    session.commit()


def _connected(registry: SessionRegistry, user: User, namespace: str) -> SocketSession:
    """What the connect registered: the namespace it read before the change."""
    joined = SocketSession(
        user.id,
        datetime.now(UTC) + timedelta(minutes=15),
        visitor=user.role is Role.VISITOR,
        namespace=namespace,
    )
    registry.add(SID, joined)
    return joined


def _recheck(session: Session, registry: SessionRegistry, joined: SocketSession) -> Rooms:
    rooms = Rooms()
    current = live_namespaces(session, [joined.user_id]).get(joined.user_id)
    recheck_namespace(registry, SID, joined, current, join=rooms.join, leave=rooms.leave)
    return rooms


def test_a_new_simulation_during_the_connect_moves_the_socket_to_the_new_room(
    db_session: Session, make_user: MakeUser
) -> None:
    visitor = make_user(Role.VISITOR)
    old = _sandbox(db_session, visitor)
    registry = SessionRegistry()
    assert registry.sessions_of(visitor.id) == {}  # the restart's disconnect finds nobody
    _end(db_session, old)
    new = _sandbox(db_session, visitor)  # the restart commits before the socket registers
    joined = _connected(registry, visitor, old)

    rooms = _recheck(db_session, registry, joined)

    assert rooms.moves == [("leave", namespace_room(old)), ("join", namespace_room(new))]
    assert registry.get(SID) == SocketSession(
        visitor.id, joined.expires_at, visitor=True, namespace=new
    )


def test_a_visitor_whose_run_ended_during_the_connect_is_refused_and_unregistered(
    db_session: Session, make_user: MakeUser
) -> None:
    visitor = make_user(Role.VISITOR)
    old = _sandbox(db_session, visitor)
    registry = SessionRegistry()
    _end(db_session, old)
    joined = _connected(registry, visitor, old)

    with pytest.raises(Refused) as refused:
        _recheck(db_session, registry, joined)

    assert refused.value.error_args == {"message": SANDBOX_REQUIRED}
    assert registry.get(SID) is None


def test_an_admin_whose_run_ended_during_the_connect_keeps_the_old_room(
    db_session: Session, make_user: MakeUser
) -> None:
    """As the sweep does: an admin keeps ``all`` and needs no reconnect."""
    admin = make_user(Role.ADMIN)
    old = _sandbox(db_session, admin)
    registry = SessionRegistry()
    _end(db_session, old)
    joined = _connected(registry, admin, old)

    rooms = _recheck(db_session, registry, joined)

    assert rooms.moves == []
    assert registry.get(SID) == joined


@pytest.mark.parametrize("role", [Role.VISITOR, Role.ADMIN])
def test_an_unchanged_namespace_moves_nothing(
    db_session: Session, make_user: MakeUser, role: Role
) -> None:
    user = make_user(role)
    namespace = _sandbox(db_session, user)
    registry = SessionRegistry()
    joined = _connected(registry, user, namespace)

    rooms = _recheck(db_session, registry, joined)

    assert rooms.moves == []
    assert registry.get(SID) == joined
