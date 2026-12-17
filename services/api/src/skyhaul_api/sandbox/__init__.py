"""Visitor sandboxes of the public demo (ADR 0019): the manager, its worker pool and the reaper.

``init_sandboxes`` runs only with ``SANDBOX_ENABLED=true``. With sandboxes off nothing here
starts: no reaper, no worker threads, and no simulator setting is read.
"""

from __future__ import annotations

import uuid
from typing import Final

import redis
from flask import Flask
from skyhaul_fleet_core.clock import Clock
from skyhaul_fleet_core.settings import SettingsError
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from skyhaul_api.clock import app_clock
from skyhaul_api.config import Config
from skyhaul_api.realtime import namespace_changed
from skyhaul_api.sandbox.area import load_area
from skyhaul_api.sandbox.control import ControlClient, HttpControlClient
from skyhaul_api.sandbox.manager import SandboxManager
from skyhaul_api.sandbox.reaper import Reaper
from skyhaul_api.sandbox.worker import SandboxWorker

SANDBOX_KEY: Final = "skyhaul.sandbox"
REAPER_KEY: Final = "skyhaul.sandbox_reaper"


def init_sandboxes(
    app: Flask,
    config: Config,
    engine: Engine,
    sessions: sessionmaker[Session],
    redis_client: redis.Redis,
    control: ControlClient | None = None,
    clock: Clock | None = None,
) -> SandboxManager:
    """Wire the manager into ``app`` and start the reaper. ``control`` replaces the HTTP
    client (tests). Raises ``SettingsError`` when the demo area file is missing."""
    clock = clock or app_clock(app)
    try:
        demo_area = load_area()
    except FileNotFoundError:
        raise SettingsError(
            "the demo area file contracts/geo/demo-area.v1.json is missing"
        ) from None

    def follow(user_id: uuid.UUID, namespace: str) -> int:
        return namespace_changed(app, user_id, namespace)

    manager = SandboxManager(
        app=app,
        sessions=sessions,
        redis_client=redis_client,
        control=control or HttpControlClient(config.sim_control_url, config.sim_control_token),
        worker=SandboxWorker(),
        area=demo_area,
        max_drones_total=config.sandbox_max_drones_total,
        idle_s=config.sandbox_idle_s,
        heartbeat_timeout_s=config.sandbox_heartbeat_timeout_s,
        namespace_changed=follow,
        clock=clock,
    )
    reaper = Reaper(manager, engine, sessions, redis_client, config.sandbox_reaper_s, clock)
    reaper.start()
    app.extensions[SANDBOX_KEY] = manager
    app.extensions[REAPER_KEY] = reaper
    return manager


def stop_sandboxes(app: Flask) -> None:
    """Stop the reaper and the worker pool (tests, shutdown)."""
    reaper: Reaper | None = app.extensions.get(REAPER_KEY)
    if reaper is not None:
        reaper.stop()
    manager: SandboxManager | None = app.extensions.get(SANDBOX_KEY)
    if manager is not None:
        manager.worker.shutdown()
