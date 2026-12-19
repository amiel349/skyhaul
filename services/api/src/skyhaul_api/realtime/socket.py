"""Socket.IO namespace ``/fleet`` (ADR 0014, m2-design section 9).

Flask-SocketIO runs in ``threading`` mode: no eventlet or gevent monkey-patching, so pika,
SQLAlchemy and redis-py behave as in the rest of the API. Under gunicorn's ``gthread``
worker each socket holds one of the worker's threads; WebSocket goes through
``simple-websocket``. One process in M2, so the in-memory session list is complete.

- Connect: the token comes only from the Socket.IO ``auth`` payload. A ``token`` in the query
  string is refused (URLs get logged). The user must exist and be active; the server joins
  the rooms from the database: staff join ``all`` and ``role:<role>`` (an admin with a live
  sandbox also its ``ns:<namespace>``, #111), a visitor joins ``ns:<namespace>`` of their
  sandbox (ADR 0019). Refusals answer ``connect_error`` with
  ``{"message": ...}``: ``unauthorized``, ``token_expired``, or ``sandbox_required`` for a
  visitor without a sandbox.
- No client event has a handler, so anything a client sends (a ``join`` included) is ignored.
- The sweep thread disconnects sessions whose token expired or whose user was disabled, and
  visitor sessions whose user now has a sandbox in another namespace; an admin's socket in
  that case is moved to the new room instead (it keeps ``all``, so no reconnect is needed).
- When a sandbox changes namespace (``namespace_changed``), the owner's visitor sockets are
  disconnected and reconnect into the new room; the owner's admin sockets leave the old
  ``ns:`` room and enter the new one, so an admin never loops through reconnects.
  A connect registers the socket first and reads the namespace again after joining: a change
  committed before that second read is joined directly, and a change committed after it
  finds the socket registered. A disconnect that reaches a socket still inside its connect
  handler does nothing (python-socketio), so the sweep's namespace check is the backstop,
  and it also covers a namespace change made by another API process.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Final

from flask import Flask, request
from flask_socketio import SocketIO, join_room, leave_room
from skyhaul_fleet_core.clock import Clock
from skyhaul_fleet_core.models import User

# python-socketio turns this one (not the builtin) into connect_error {"message": ...}.
from socketio.exceptions import ConnectionRefusedError as Refused
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from skyhaul_api import tenancy
from skyhaul_api.auth.permissions import Permission, has_permission
from skyhaul_api.auth.tokens import ExpiredTokenError, InvalidTokenError, verify_claims
from skyhaul_api.realtime.rooms import namespace_room, rooms_for

log = logging.getLogger(__name__)

NAMESPACE: Final = "/fleet"
ASYNC_MODE: Final = "threading"
UNAUTHORIZED: Final = "unauthorized"
TOKEN_EXPIRED: Final = "token_expired"  # noqa: S105 - a refusal reason, not a secret
SANDBOX_REQUIRED: Final = "sandbox_required"


@dataclass(frozen=True)
class SocketSession:
    user_id: uuid.UUID
    expires_at: datetime
    # The socket is in ns:<namespace> of this sandbox (a visitor's or an admin's own).
    visitor: bool = False
    namespace: str | None = None


class SessionRegistry:
    """Connected sockets of this process, keyed by sid. Shared by handler and sweep threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, SocketSession] = {}

    def add(self, sid: str, session: SocketSession) -> None:
        with self._lock:
            self._sessions[sid] = session

    def remove(self, sid: str) -> None:
        with self._lock:
            self._sessions.pop(sid, None)

    def snapshot(self) -> dict[str, SocketSession]:
        with self._lock:
            return dict(self._sessions)

    def get(self, sid: str) -> SocketSession | None:
        with self._lock:
            return self._sessions.get(sid)

    def sessions_of(self, user_id: uuid.UUID) -> dict[str, SocketSession]:
        with self._lock:
            return {sid: s for sid, s in self._sessions.items() if s.user_id == user_id}

    def update(self, sid: str, session: SocketSession) -> bool:
        """Replace a registered session; False (nothing added) if the socket is gone."""
        with self._lock:
            if sid not in self._sessions:
                return False
            self._sessions[sid] = session
            return True


def recheck_namespace(
    registry: SessionRegistry,
    sid: str,
    joined: SocketSession,
    namespace: str | None,
    *,
    join: Callable[[str], None],
    leave: Callable[[str], None],
) -> None:
    """The #83 race. ``joined`` is what the connect registered and joined, ``namespace`` the
    user's live namespace read again after that. The sandbox may have changed namespace in
    between, and its disconnect (or an admin's room move) then missed this socket: move it
    to the new room (``leave`` and ``join`` take a room name), or, for a visitor whose run
    ended, unregister it and refuse the connect. An admin whose run ended meanwhile keeps
    the old room, as the sweep does."""
    if namespace == joined.namespace or (namespace is None and not joined.visitor):
        return
    if joined.namespace is not None:
        leave(namespace_room(joined.namespace))
    if namespace is None:
        registry.remove(sid)
        raise Refused(SANDBOX_REQUIRED)
    join(namespace_room(namespace))
    registry.add(sid, replace(joined, namespace=namespace))


def stale_sids(
    sessions: dict[str, SocketSession],
    active_user_ids: set[uuid.UUID],
    now: datetime,
    namespaces: Mapping[uuid.UUID, str] | None = None,
) -> list[str]:
    """Sessions whose token has expired or whose user is gone or inactive, and (given the
    visitors' current live ``namespaces``) visitor sessions whose user now has a sandbox in
    another namespace. A run that simply ended keeps its socket: nothing is sent to its old
    room any more, and the client still gets the final ``sandbox.updated``."""
    return [
        sid
        for sid, session in sessions.items()
        if session.expires_at <= now
        or session.user_id not in active_user_ids
        or (
            namespaces is not None
            and session.visitor
            and namespaces.get(session.user_id, session.namespace) != session.namespace
        )
    ]


def init_socketio(
    app: Flask,
    sessions: sessionmaker[Session],
    jwt_secret: str,
    registry: SessionRegistry,
    clock: Clock,
) -> SocketIO:
    socketio = SocketIO(app, async_mode=ASYNC_MODE, logger=False, engineio_logger=False)

    @socketio.on("connect", namespace=NAMESPACE)
    def on_connect(auth: Any = None) -> None:
        if "token" in request.args:
            log.warning("socket refused: token in the query string")
            raise Refused(UNAUTHORIZED)
        token = auth.get("token") if isinstance(auth, dict) else None
        if not isinstance(token, str) or not token:
            raise Refused(UNAUTHORIZED)
        try:
            claims = verify_claims(token, jwt_secret, clock.utcnow())
        except ExpiredTokenError:
            raise Refused(TOKEN_EXPIRED) from None
        except InvalidTokenError:
            raise Refused(UNAUTHORIZED) from None
        with sessions() as session:
            user = session.get(User, claims.user_id)
            if user is None or not user.is_active:
                raise Refused(UNAUTHORIZED)
            principal = tenancy.principal_for(user)
        rooms = rooms_for(principal)
        if rooms is None:
            log.info("socket refused: visitor without a sandbox")
            raise Refused(SANDBOX_REQUIRED)
        sid: str = request.sid  # type: ignore[attr-defined]
        visitor = not tenancy.is_staff(principal.role)
        registry.add(
            sid, SocketSession(claims.user_id, claims.expires_at, visitor, principal.namespace)
        )
        for room in rooms:
            join_room(room, sid=sid, namespace=NAMESPACE)
        if has_permission(principal.role, Permission.SANDBOX_USE):
            # Read again now that the socket is registered and in its rooms (#83).
            current = tenancy.visitor_namespace(claims.user_id)
            recheck_namespace(
                registry,
                sid,
                SocketSession(claims.user_id, claims.expires_at, visitor, principal.namespace),
                current,
                join=lambda room: join_room(room, sid=sid, namespace=NAMESPACE),
                leave=lambda room: leave_room(room, sid=sid, namespace=NAMESPACE),
            )

    @socketio.on("disconnect", namespace=NAMESPACE)
    def on_disconnect(*_args: Any) -> None:
        registry.remove(request.sid)  # type: ignore[attr-defined]

    return socketio


def moved_sids(
    sessions: dict[str, SocketSession], namespaces: Mapping[uuid.UUID, str]
) -> list[tuple[str, str]]:
    """``(sid, new namespace)`` for staff sockets whose user (an admin) now has a live sandbox
    in another namespace than the room the socket is in."""
    return [
        (sid, namespaces[session.user_id])
        for sid, session in sessions.items()
        if not session.visitor
        and session.user_id in namespaces
        and namespaces[session.user_id] != session.namespace
    ]


def move_staff_socket(server: Any, registry: SessionRegistry, sid: str, namespace: str) -> bool:
    """Move a staff socket from its ``ns:`` room (if any) into ``ns:<namespace>``, without a
    disconnect: it keeps ``all`` and its role room. False if it is gone, a visitor's, or
    there already. ``server`` is the python-socketio server."""
    current = registry.get(sid)
    if current is None or current.visitor or current.namespace == namespace:
        return False
    if not registry.update(sid, replace(current, namespace=namespace)):
        return False
    try:
        if current.namespace is not None:
            server.leave_room(sid, namespace_room(current.namespace), namespace=NAMESPACE)
        server.enter_room(sid, namespace_room(namespace), namespace=NAMESPACE)
    except (KeyError, ValueError) as exc:  # the socket closed meanwhile
        log.info("socket room move skipped (%s)", type(exc).__name__)
        return False
    return True


class ExpirySweep:
    """Every ``every_s`` seconds, disconnect stale sessions and move admin sockets whose
    sandbox changed namespace. A reconnect authenticates again."""

    def __init__(
        self,
        registry: SessionRegistry,
        sessions: sessionmaker[Session],
        disconnect: Callable[[str], None],
        every_s: float,
        clock: Clock,
        move: Callable[[str, str], bool] | None = None,
    ) -> None:
        self._clock = clock
        self._registry = registry
        self._sessions = sessions
        self._disconnect = disconnect
        self._move = move
        self._every_s = every_s
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="socket-sweep", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(5)

    def _run(self) -> None:
        while not self._stop.wait(self._every_s):
            try:
                self.sweep()
            except Exception:  # a database outage must not end the sweep
                log.exception("socket sweep failed")

    def sweep(self) -> int:
        current = self._registry.snapshot()
        if not current:
            return 0
        user_ids = {s.user_id for s in current.values()}
        with self._sessions() as session:
            active = set(
                session.scalars(
                    select(User.id).where(User.id.in_(user_ids), User.is_active.is_(True))
                )
            )
            namespaces = tenancy.live_namespaces(session, user_ids)
        stale = stale_sids(current, active, self._clock.utcnow(), namespaces)
        for sid in stale:
            self._registry.remove(sid)
            self._disconnect(sid)
        if stale:
            log.info("socket sweep disconnected %d sessions", len(stale))
        if self._move is not None:
            for sid, namespace in moved_sids(current, namespaces):
                if sid not in stale:
                    self._move(sid, namespace)
        return len(stale)
