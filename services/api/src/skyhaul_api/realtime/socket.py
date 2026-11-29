"""Socket.IO namespace ``/fleet`` (ADR 0014, m2-design section 9).

Flask-SocketIO runs in ``threading`` mode: no eventlet or gevent monkey-patching, so pika,
SQLAlchemy and redis-py behave as in the rest of the API. Under gunicorn's ``gthread``
worker each socket holds one of the worker's threads; WebSocket goes through
``simple-websocket``. One process in M2, so the in-memory session list is complete.

- Connect: the token comes only from the Socket.IO ``auth`` payload. A ``token`` in the query
  string is refused (URLs get logged). The user must exist and be active; the server joins
  the rooms from the database: staff join ``all`` and ``role:<role>``, a visitor joins
  ``ns:<namespace>`` of their sandbox (ADR 0019). Refusals answer ``connect_error`` with
  ``{"message": ...}``: ``unauthorized``, ``token_expired``, or ``sandbox_required`` for a
  visitor without a sandbox.
- No client event has a handler, so anything a client sends (a ``join`` included) is ignored.
- The sweep thread disconnects sessions whose token expired or whose user was disabled, and
  visitor sessions whose user now has a sandbox in another namespace.
- ``SessionRegistry.sids_of`` finds a user's sockets, so a visitor whose sandbox changes
  namespace is disconnected and reconnects into the new room (``disconnect_namespace_user``).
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
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from flask import Flask, request
from flask_socketio import SocketIO, join_room, leave_room
from skyhaul_fleet_core.models import User

# python-socketio turns this one (not the builtin) into connect_error {"message": ...}.
from socketio.exceptions import ConnectionRefusedError as Refused
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from skyhaul_api import tenancy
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
    # A visitor's socket is in ns:<namespace> of the sandbox it connected with.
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

    def sids_of(self, user_id: uuid.UUID) -> list[str]:
        with self._lock:
            return [sid for sid, s in self._sessions.items() if s.user_id == user_id]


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
    app: Flask, sessions: sessionmaker[Session], jwt_secret: str, registry: SessionRegistry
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
            claims = verify_claims(token, jwt_secret)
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
        if visitor:
            _recheck_namespace(sid, claims.user_id, claims.expires_at, principal.namespace)

    def _recheck_namespace(
        sid: str, user_id: uuid.UUID, expires_at: datetime, joined: str | None
    ) -> None:
        """The #83 race: the sandbox may have changed namespace between the first read and
        the registration, and its disconnect then missed this socket."""
        namespace = tenancy.visitor_namespace(user_id)
        if namespace == joined:
            return
        if joined is not None:
            leave_room(namespace_room(joined), sid=sid, namespace=NAMESPACE)
        if namespace is None:
            registry.remove(sid)
            raise Refused(SANDBOX_REQUIRED)
        join_room(namespace_room(namespace), sid=sid, namespace=NAMESPACE)
        registry.add(sid, SocketSession(user_id, expires_at, True, namespace))

    @socketio.on("disconnect", namespace=NAMESPACE)
    def on_disconnect(*_args: Any) -> None:
        registry.remove(request.sid)  # type: ignore[attr-defined]

    return socketio


class ExpirySweep:
    """Every ``every_s`` seconds, disconnect stale sessions. A reconnect authenticates again."""

    def __init__(
        self,
        registry: SessionRegistry,
        sessions: sessionmaker[Session],
        disconnect: Callable[[str], None],
        every_s: float,
    ) -> None:
        self._registry = registry
        self._sessions = sessions
        self._disconnect = disconnect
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
        visitor_ids = {s.user_id for s in current.values() if s.visitor}
        with self._sessions() as session:
            active = set(
                session.scalars(
                    select(User.id).where(User.id.in_(user_ids), User.is_active.is_(True))
                )
            )
            namespaces = tenancy.live_namespaces(session, visitor_ids)
        stale = stale_sids(current, active, datetime.now(UTC), namespaces)
        for sid in stale:
            self._registry.remove(sid)
            self._disconnect(sid)
        if stale:
            log.info("socket sweep disconnected %d sessions", len(stale))
        return len(stale)
