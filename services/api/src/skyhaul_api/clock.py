"""The app's clock (``create_app(clock=)``): one ``Clock`` for every sweep, deadline and expiry
the API decides on, so a test moves time with ``FakeClock.advance`` instead of waiting.

Times the database writes itself (``func.now()`` in a statement) stay on the database's clock.
Rate-limit windows are Redis TTLs set by the limiter library; no Python clock moves them.
"""

from __future__ import annotations

from typing import Final, cast

from flask import Flask
from skyhaul_fleet_core.clock import Clock

CLOCK_KEY: Final = "skyhaul.clock"


def app_clock(app: Flask) -> Clock:
    return cast(Clock, app.extensions[CLOCK_KEY])
