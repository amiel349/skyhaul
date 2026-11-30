"""Polling for state that nothing pushes to the test, always with a timeout.

There are three kinds of waiting (docs/architecture/m4-e2e.md):

1. UI state: Playwright's ``expect``, used directly and never wrapped here.
2. Pushed events: the event listener blocks until it is notified. It does not poll.
3. Everything else (REST, Postgres, Redis, the simulator): ``Waiter``.

``Waiter`` is the only place in the framework that pauses between checks.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Final

FIRST_INTERVAL_S: Final = 0.1
MAX_INTERVAL_S: Final = 1.0
BACKOFF: Final = 2.0


class WaitTimeout(AssertionError):
    """The state never arrived. An assertion error: the system did not do what was expected."""


def _interruptible_pause(seconds: float) -> None:
    # An event wait, so Ctrl-C and pytest-timeout's signal interrupt it at once.
    threading.Event().wait(seconds)


class Waiter:
    def __init__(
        self,
        *,
        timeout: float,
        redact: Callable[[str], str],
        clock: Callable[[], float] = time.monotonic,
        pause: Callable[[float], None] = _interruptible_pause,
    ) -> None:
        """``timeout`` is the default of ``wait_until``. ``redact`` cleans the failure message."""
        self._timeout = timeout
        self._redact = redact
        self._clock = clock
        self._pause = pause

    def wait_until[T](
        self,
        probe: Callable[[], T],
        condition: Callable[[T], bool],
        *,
        description: str,
        timeout: float | None = None,
        ignore: tuple[type[Exception], ...] = (),
    ) -> T:
        """The first probed value that meets ``condition``.

        ``description`` names the awaited state. Exceptions listed in ``ignore`` mean "not
        yet"; any other exception is raised at once.
        """
        limit = self._timeout if timeout is None else timeout
        started = self._clock()
        interval = FIRST_INTERVAL_S
        while True:
            try:
                value = probe()
                if condition(value):
                    return value
                last = f"last value: {value!r}"
            except ignore as exc:
                last = f"last ignored error: {type(exc).__name__}: {exc}"
            elapsed = self._clock() - started
            if elapsed >= limit:
                raise WaitTimeout(
                    self._redact(
                        f"timed out waiting for {description} after {elapsed:.1f}s "
                        f"(limit {limit:g}s); {last}"
                    )
                )
            self._pause(min(interval, limit - elapsed))
            interval = min(interval * BACKOFF, MAX_INTERVAL_S)
