"""Every timeout of the E2E framework, in seconds. No other module holds a timeout number.

One environment variable, ``E2E_TIMEOUT_MULTIPLIER``, scales them all for a slow machine.
Separate from ``Settings`` so the pytest plugin can read the per-test timeout before (and
without) a running stack.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

MULTIPLIER_VARIABLE: Final = "E2E_TIMEOUT_MULTIPLIER"


@dataclass(frozen=True)
class Timeouts:
    ui_expect: float = 10.0
    """Playwright's ``expect``: UI state."""
    http: float = 10.0
    """One network call: an HTTP request, a database or Redis query."""
    event: float = 10.0
    """A pushed event (the Socket.IO listener blocks on its notification)."""
    poll: float = 10.0
    """``Waiter``: state that nothing pushes to the test."""
    slow_operation: float = 30.0
    """A wait known to be slow, for example a new drone's first telemetry."""
    test: float = 90.0
    """One E2E test with its fixtures (pytest-timeout)."""

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Timeouts:
        """The defaults times the multiplier. ``ValueError`` names the variable if it is bad."""
        multiplier = _multiplier(env.get(MULTIPLIER_VARIABLE, "").strip())
        defaults = dataclasses.asdict(cls())
        return cls(**{name: seconds * multiplier for name, seconds in defaults.items()})


def _multiplier(raw: str) -> float:
    if not raw:
        return 1.0
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if not (math.isfinite(value) and value > 0):
        raise ValueError(f"{MULTIPLIER_VARIABLE} must be a positive number")
    return value
