"""Clearing battery alerts on real Postgres and Redis as the ingestor role (#110): a fresh
flusher (a restarted ingestor) seeds the alerts left open, and a recovered BATTERY message
clears the older ones. A removed one is cleared but not pushed; a newer one stays open."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import redis
from skyhaul_contracts.codec import Codec
from skyhaul_contracts.types import MessageType
from skyhaul_contracts.v1 import BatteryPayload
from skyhaul_fleet_core.db import make_engine, make_session_factory
from skyhaul_fleet_core.models import Alert, AlertCode, AlertSeverity, AlertSource
from skyhaul_ingestor.batch import Batch, Flusher, Pending
from skyhaul_ingestor.handlers import handle
from skyhaul_ingestor.registry import RegistryCache
from skyhaul_ingestor.state import StateWriter
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from .conftest import Stack

pytestmark = pytest.mark.integration

codec = Codec()


class RecordingState(StateWriter):
    def __init__(self, client: redis.Redis) -> None:
        super().__init__(client)
        self.published: list[dict[str, Any]] = []

    def publish(self, events: Sequence[dict[str, Any]]) -> None:
        super().publish(events)
        self.published.extend(events)


def add_alert(
    engine: Engine, drone_id: str, code: AlertCode, raised_at: datetime, removed: bool = False
) -> Alert:
    with Session(engine, expire_on_commit=False) as session, session.begin():
        alert = Alert(
            drone_id=drone_id,
            code=code,
            severity=AlertSeverity.WARNING,
            message="battery low",
            value=19.0,
            source=AlertSource.DRONE,
            raised_at=raised_at,
            deleted_at=datetime.now(UTC) if removed else None,
        )
        session.add(alert)
    return alert


def test_a_restarted_ingestor_clears_older_open_battery_alerts_when_the_battery_recovers(
    stack: Stack,
    engine: Engine,
    drone_id: str,
    register: Callable[[str], None],
    redis_client: redis.Redis,
) -> None:
    register(drone_id)
    now = datetime.now(UTC)
    old_low = add_alert(engine, drone_id, AlertCode.LOW_BATTERY, now - timedelta(days=2))
    removed = add_alert(
        engine, drone_id, AlertCode.CRITICAL_BATTERY, now - timedelta(days=2), removed=True
    )
    newer = add_alert(engine, drone_id, AlertCode.LOW_BATTERY, now + timedelta(hours=1))
    sessions = make_session_factory(make_engine(stack.ingestor_url, pool_size=1))
    state = RecordingState(redis_client)
    flusher = Flusher(sessions, RegistryCache(), state, Counter())
    batch = Batch()
    msg = codec.new(
        MessageType.BATTERY, drone_id, BatteryPayload(charge_pct=80, est_remaining_s=900), None
    )
    batch.add(Pending(1, drone_id, handle(msg, now)), now=0.0)

    flusher.flush(batch, lambda _tag: None)

    with Session(engine) as session:
        cleared = {a.id: session.get_one(Alert, a.id).cleared_at for a in (old_low, removed, newer)}
    assert (cleared[old_low.id] is not None, cleared[removed.id] is not None) == (True, True)
    assert cleared[newer.id] is None  # raised after the reading: older telemetry keeps it
    assert [(e["event"], e["data"]["id"]) for e in state.published] == [
        ("alert.updated", str(old_low.id))
    ]
