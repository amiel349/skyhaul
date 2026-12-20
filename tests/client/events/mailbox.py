"""A bounded, thread-safe buffer of what arrived, with blocking waits.

For everything pushed to the framework from another thread: Socket.IO events and the commands
a fake drone receives. What arrived before the wait is kept, so there is no race between
acting and waiting. A wait blocks on a condition until something arrives: it does not poll.

Items are never consumed, so two waits can match the same one and their order does not
matter. The buffer never drops silently: once it is full, or its source broke, every wait
that finds no match fails and says why.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Final

from tests.client.waits import WaitTimeout

SHOWN_IN_FAILURES: Final = 20
"""How many of the newest items a failure message lists."""


class MailboxBrokenError(AssertionError):
    """Nothing more can be trusted to arrive: the source broke or the buffer overflowed."""


class Mailbox[T]:
    def __init__(
        self,
        *,
        capacity: int,
        redact: Callable[[str], str],
        summarize: Callable[[T], str],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """``summarize`` says what one item was, for failure messages; they are redacted."""
        self._capacity = capacity
        self._redact = redact
        self._summarize = summarize
        self._clock = clock
        self._items: list[T] = []
        self._problem: str | None = None
        self._changed = threading.Condition()

    def put(self, item: T) -> None:
        with self._changed:
            if len(self._items) >= self._capacity:
                self._set_problem(f"overflow: more than {self._capacity} items arrived")
            else:
                self._items.append(item)
            self._changed.notify_all()

    def fail(self, problem: str) -> None:
        """The source broke. Waits that are blocked now fail at once. The first problem is
        the one reported."""
        with self._changed:
            self._set_problem(problem)
            self._changed.notify_all()

    @property
    def problem(self) -> str | None:
        with self._changed:
            return self._problem

    def wait_for(self, match: Callable[[T], bool], *, description: str, timeout: float) -> T:
        """The first item, in order of arrival, that ``match`` accepts: one already here, or
        the next to arrive within ``timeout`` seconds."""
        started = self._clock()
        checked = 0
        with self._changed:
            while True:
                for item in self._items[checked:]:
                    if match(item):
                        return item
                checked = len(self._items)
                if self._problem is not None:
                    raise MailboxBrokenError(
                        self._message(f"cannot wait for {description}: {self._problem}")
                    )
                remaining = timeout - (self._clock() - started)
                if remaining <= 0:
                    raise WaitTimeout(
                        self._message(f"timed out waiting for {description} after {timeout:g}s")
                    )
                self._changed.wait(remaining)

    def arrived(self, match: Callable[[T], bool], *, description: str) -> list[T]:
        """Every item that ``match`` accepts that has arrived so far, in order of arrival: for
        a test that has already waited for a later item and counts the earlier ones. Raises
        if the source broke or the buffer overflowed, because the list could be short."""
        with self._changed:
            if self._problem is not None:
                raise MailboxBrokenError(
                    self._message(f"cannot count {description}: {self._problem}")
                )
            return [item for item in self._items if match(item)]

    def _set_problem(self, problem: str) -> None:
        if self._problem is None:
            self._problem = problem

    def _message(self, what: str) -> str:
        newest = [f"  {self._summarize(item)}" for item in self._items[-SHOWN_IN_FAILURES:]]
        seen = "\n".join(newest) or "  nothing"
        return self._redact(f"{what}\n{len(self._items)} arrived; the newest:\n{seen}")
