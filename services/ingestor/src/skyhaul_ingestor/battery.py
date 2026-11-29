"""Clearing battery alerts when the battery recovers (#110).

A drone raises LOW_BATTERY at or below 20 % and CRITICAL_BATTERY at or below 10 % (m1-design,
the simulator's ``check_alerts``). The ingestor clears an open one when a BATTERY message
newer than the alert shows the charge above the alert's threshold plus a margin, so a charge
hovering around the threshold cannot raise and clear in turn.

``OpenBatteryAlerts`` keeps, per drone and code, the newest ``raised_at`` of the open alerts,
so a BATTERY message with nothing to clear costs no query. It is seeded once from the
database (alerts left open before a restart) and changed only after a commit.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from skyhaul_fleet_core.models import AlertCode

CLEAR_MARGIN_PCT: Final = 5.0
THRESHOLDS_PCT: Final = {AlertCode.LOW_BATTERY: 20.0, AlertCode.CRITICAL_BATTERY: 10.0}
BATTERY_CODES: Final = frozenset(THRESHOLDS_PCT)

type Key = tuple[str, AlertCode]


@dataclass(frozen=True)
class Reading:
    """A BATTERY message: the drone's charge at the drone's ``ts``."""

    drone_id: str
    ts: datetime
    charge_pct: float


@dataclass(frozen=True)
class Clear:
    """Clear the drone's open alerts of ``code`` raised before ``before``."""

    drone_id: str
    code: AlertCode
    before: datetime


def recovered(code: AlertCode, charge_pct: float) -> bool:
    return charge_pct > THRESHOLDS_PCT[code] + CLEAR_MARGIN_PCT


class OpenBatteryAlerts:
    def __init__(self) -> None:
        self._newest: dict[Key, datetime] = {}
        self.seeded = False

    def plan(
        self, raised: Iterable[tuple[Key, datetime]], readings: Iterable[Reading]
    ) -> tuple[list[Clear], dict[Key, datetime]]:
        """The clears for this batch and the open set after them, without changing this one
        (the caller commits first, then ``replace``s). ``raised`` are the alerts just inserted.

        Per drone and code, the newest recovered reading clears every alert raised before it.
        If an alert at least as new stays open (delayed telemetry, or a new drop in the same
        batch), the entry stays, so a later reading can still clear it."""
        newest = dict(self._newest)
        for key, raised_at in raised:
            newest[key] = max(raised_at, newest.get(key, raised_at))
        latest: dict[Key, datetime] = {}
        for reading in readings:
            for code in BATTERY_CODES:
                key = (reading.drone_id, code)
                if key in newest and recovered(code, reading.charge_pct):
                    latest[key] = max(reading.ts, latest.get(key, reading.ts))
        clears = [Clear(drone_id, code, ts) for (drone_id, code), ts in latest.items()]
        for clear in clears:
            if newest[(clear.drone_id, clear.code)] < clear.before:
                del newest[(clear.drone_id, clear.code)]
        return clears, newest

    def replace(self, newest: dict[Key, datetime]) -> None:
        self._newest = newest
        self.seeded = True
