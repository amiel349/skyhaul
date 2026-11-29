from __future__ import annotations

import pytest
from skyhaul_ingestor import store


@pytest.fixture(autouse=True)
def no_open_battery_alerts(monkeypatch: pytest.MonkeyPatch) -> None:
    """The flusher seeds its open battery alerts from the database once; the unit tests
    have none (their sessions are stand-ins)."""
    monkeypatch.setattr(store, "open_battery_alerts", lambda _session: [])
