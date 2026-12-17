"""Realtime push over Socket.IO (ADR 0014): ``init_realtime`` wires the namespace, the
Redis fan-out thread and the expiry sweep into the API app."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any, Final

from flask import Flask
from flask_socketio import SocketIO
from skyhaul_fleet_core.clock import Clock
from sqlalchemy.orm import Session, sessionmaker

from skyhaul_api.clock import app_clock
from skyhaul_api.config import Config
from skyhaul_api.realtime.fanout import EventFanout
from skyhaul_api.realtime.socket import (
    NAMESPACE,
    ExpirySweep,
    SessionRegistry,
    init_socketio,
    move_staff_socket,
)

SOCKETIO_KEY: Final = "skyhaul.socketio"
FANOUT_KEY: Final = "skyhaul.fanout"
SWEEP_KEY: Final = "skyhaul.socket_sweep"
NAMESPACE_CHANGED_KEY: Final = "skyhaul.socket_namespace_changed"


def init_realtime(
    app: Flask, config: Config, sessions: sessionmaker[Session], clock: Clock | None = None
) -> SocketIO:
    registry = SessionRegistry()
    clock = clock or app_clock(app)
    socketio = init_socketio(app, sessions, config.jwt_secret, registry, clock)

    def emit(event: str, data: dict[str, Any], rooms: tuple[str, ...]) -> None:
        # python-socketio takes a list of rooms and sends once per socket; the stubs only
        # know a single room.
        socketio.emit(event, data, to=list(rooms), namespace=NAMESPACE)  # type: ignore[arg-type]

    def disconnect(sid: str) -> None:
        server: Any = socketio.server  # type: ignore[attr-defined]  # missing from the stubs
        server.disconnect(sid, namespace=NAMESPACE)

    def move(sid: str, namespace: str) -> bool:
        server: Any = socketio.server  # type: ignore[attr-defined]  # missing from the stubs
        return move_staff_socket(server, registry, sid, namespace)

    def namespace_changed(user_id: uuid.UUID, namespace: str) -> int:
        changed = 0
        for sid, session in registry.sessions_of(user_id).items():
            if session.visitor:
                registry.remove(sid)
                disconnect(sid)
                changed += 1
            elif move(sid, namespace):
                changed += 1
        return changed

    fanout = EventFanout(config.redis_url, emit)
    sweep = ExpirySweep(registry, sessions, disconnect, config.socket_sweep_s, clock, move)
    fanout.start()
    sweep.start()
    app.extensions[SOCKETIO_KEY] = socketio
    app.extensions[FANOUT_KEY] = fanout
    app.extensions[SWEEP_KEY] = sweep
    app.extensions[NAMESPACE_CHANGED_KEY] = namespace_changed
    return socketio


def namespace_changed(app: Flask, user_id: uuid.UUID, namespace: str) -> int:
    """The user's sandbox now has ``namespace`` (ADR 0019, #85, #111). Their visitor sockets
    in this process are disconnected and reconnect into the new room; their admin sockets
    move from the old ``ns:`` room to the new one and stay connected. Returns the number of
    sockets changed; 0 when realtime is not running in this app."""
    changed: Callable[[uuid.UUID, str], int] | None = app.extensions.get(NAMESPACE_CHANGED_KEY)
    return 0 if changed is None else changed(user_id, namespace)


def stop_realtime(app: Flask) -> None:
    for key in (FANOUT_KEY, SWEEP_KEY):
        worker = app.extensions.get(key)
        if worker is not None:
            worker.stop()
