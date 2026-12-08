"""Space provider calls so a rolling minute never holds more than the free tier allows."""

from collections.abc import Callable
from time import monotonic, sleep

# A margin above an even split keeps a full minute from reaching the limit on the boundary.
MARGIN_S = 0.1


class Pacer:
    def __init__(
        self,
        requests_per_minute: int,
        *,
        wait: Callable[[float], None] = sleep,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self.interval_s = 60 / requests_per_minute + MARGIN_S
        self._wait = wait
        self._clock = clock
        self._next_request = 0.0

    def pace(self) -> None:
        """Block until the next call may start, then reserve the following slot."""
        if (remaining := self._next_request - self._clock()) > 0:
            self._wait(remaining)
        self._next_request = self._clock() + self.interval_s
