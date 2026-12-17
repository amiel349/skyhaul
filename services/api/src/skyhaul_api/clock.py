"""The app's clock (``create_app(clock=)``): one ``Clock`` for every sweep, deadline and expiry
the API decides on, so a test moves time with ``FakeClock.advance`` instead of waiting.

Waits that really block stay on real time, so the clock never has to move for them to end: the
sandbox heartbeat wait (a blocking Redis read, its length is ``sandbox_heartbeat_timeout_s``) and
the command publisher (its broker timers and retry waits are real; only its unit tests give it a
clock). A sweep or a cut-off is a decision at one moment, and that moment is the clock's.

Times the database writes itself (``func.now()`` in a statement) stay on the database's clock.
Rate-limit windows are Redis TTLs set by the limiter library; no Python clock moves them.
"""

from __future__ import annotations

from datetime import datetime
from typing import Final, cast

from flask import Flask, current_app
from skyhaul_fleet_core.clock import Clock

CLOCK_KEY: Final = "skyhaul.clock"


def app_clock(app: Flask) -> Clock:
    return cast(Clock, app.extensions[CLOCK_KEY])


def utcnow() -> datetime:
    """The app's wall time, for code that runs inside a request or an app context."""
    return app_clock(current_app).utcnow()
