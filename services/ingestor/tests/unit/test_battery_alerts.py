"""Unit tests of clearing battery alerts (#110): each code by its own threshold plus the
margin, older telemetry never clears a newer alert, a new drop is tracked again, and the
flush queries only to seed once and when an open alert has a recovered reading."""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from skyhaul_contracts.codec import Codec
from skyhaul_contracts.types import MessageType
from skyhaul_contracts.v1 import BatteryPayload
from skyhaul_fleet_core.models import Alert, AlertCode, AlertSeverity, AlertSource
from skyhaul_ingestor import store
from skyhaul_ingestor.batch import Batch, Flusher, Pending
from skyhaul_ingestor.battery import Clear, OpenBatteryAlerts, Reading
from skyhaul_ingestor.handlers import handle
from skyhaul_ingestor.registry import RegistryCache

DRONE = "u-d001"
T0 = datetime(2026, 11, 20, 12, tzinfo=UTC)
LOW, CRITICAL = AlertCode.LOW_BATTERY, AlertCode.CRITICAL_BATTERY
codec = Codec()


def at(minutes: int, pct: float) -> Reading:
    return Reading(DRONE, T0 + timedelta(minutes=minutes), pct)


def test_low_and_critical_clear_by_their_own_threshold_plus_the_margin() -> None:
    alerts = OpenBatteryAlerts()
    raised = [((DRONE, LOW), T0), ((DRONE, CRITICAL), T0)]

    clears, after = alerts.plan(raised, [at(1, 15.5)])
    assert clears == [Clear(DRONE, CRITICAL, T0 + timedelta(minutes=1))]
    assert set(after) == {(DRONE, LOW)}

    alerts.replace(after)
    assert alerts.plan([], [at(2, 25.0)])[0] == []  # 20 % + 5: not above yet
    clears, after = alerts.plan([], [at(3, 25.5)])
    assert (clears, after) == ([Clear(DRONE, LOW, T0 + timedelta(minutes=3))], {})


def test_an_older_reading_never_drops_a_newer_alert_and_a_new_drop_is_tracked_again() -> None:
    alerts = OpenBatteryAlerts()
    # Delayed telemetry from before the alert: its clear cannot reach the alert (SQL
    # ``raised_at < before``) and the alert stays tracked.
    clears, after = alerts.plan([((DRONE, LOW), at(5, 0).ts)], [at(4, 80.0)])
    assert clears == [Clear(DRONE, LOW, at(4, 0).ts)]
    assert set(after) == {(DRONE, LOW)}
    alerts.replace(after)

    clears, after = alerts.plan([], [at(6, 80.0)])
    assert (clears, after) == ([Clear(DRONE, LOW, at(6, 0).ts)], {})
    alerts.replace(after)

    # Dropped again: the new alert is tracked and the next recovery clears it.
    _, after = alerts.plan([((DRONE, LOW), at(9, 0).ts)], [at(9, 19.0)])
    alerts.replace(after)
    assert alerts.plan([], [at(12, 90.0)])[0] == [Clear(DRONE, LOW, at(12, 0).ts)]


class Sessions:
    @contextmanager
    def begin(self) -> Iterator[object]:
        yield object()


class State:
    def __init__(self) -> None:
        self.published: list[dict[str, Any]] = []

    def write(self, _updates: object, _seen: datetime) -> int:
        return 0

    def publish(self, events: list[dict[str, Any]]) -> None:
        self.published.extend(events)


def battery(pct: float) -> Pending:
    payload = BatteryPayload(charge_pct=pct, est_remaining_s=600)
    msg = codec.new(MessageType.BATTERY, DRONE, payload, None)
    return Pending(1, DRONE, handle(msg, T0))


def low_alert(cleared_at: datetime) -> Alert:
    return Alert(
        id=uuid.uuid4(),
        drone_id=DRONE,
        code=LOW,
        severity=AlertSeverity.WARNING,
        message="battery low",
        value=19.9,
        source=AlertSource.DRONE,
        raised_at=T0,
        cleared_at=cleared_at,
    )


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Fake store: a registered drone and counted battery-alert queries."""
    seen: dict[str, Any] = {"open": [], "seed": 0, "clears": []}
    monkeypatch.setattr(store, "registered_ids", lambda _s, ids: ids & {DRONE})
    monkeypatch.setattr(store, "insert_telemetry", lambda _s, rows: len(rows))

    def seed(_session: object) -> list[Any]:
        seen["seed"] += 1
        return list(seen["open"])

    def clear(_session: object, clear: Clear, cleared_at: datetime) -> list[Alert]:
        seen["clears"].append(clear)
        return [low_alert(cleared_at)]

    monkeypatch.setattr(store, "open_battery_alerts", seed)
    monkeypatch.setattr(store, "clear_battery_alerts", clear)
    return seen


def flush(flusher: Flusher, *items: Pending) -> None:
    batch = Batch()
    for item in items:
        batch.add(item, now=0.0)
    flusher.flush(batch, lambda _tag: None)


def test_battery_telemetry_with_nothing_open_costs_only_the_one_seed_query(
    calls: dict[str, Any],
) -> None:
    flusher = Flusher(Sessions(), RegistryCache(), State(), Counter())  # type: ignore[arg-type]
    for _ in range(3):
        flush(flusher, battery(80.0), battery(81.0))
    assert (calls["seed"], calls["clears"]) == (1, [])


def test_an_alert_open_before_a_restart_is_cleared_and_pushed_once(
    calls: dict[str, Any],
) -> None:
    calls["open"] = [((DRONE, LOW), T0)]  # days old, left open by the previous run
    state = State()
    flusher = Flusher(Sessions(), RegistryCache(), state, Counter())  # type: ignore[arg-type]
    flush(flusher, battery(80.0))
    flush(flusher, battery(79.0))
    assert [(c.drone_id, c.code) for c in calls["clears"]] == [(DRONE, LOW)]
    assert [(e["event"], e["data"]["code"]) for e in state.published] == [
        ("alert.updated", "LOW_BATTERY")
    ]
    assert state.published[0]["data"]["cleared_at"] is not None
