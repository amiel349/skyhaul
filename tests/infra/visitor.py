"""Anonymous visitors of the public demo, through the API, and the clean-up of every
visitor's simulation. The visitor with a browser tab is ``tests/e2e/ui/infra/visitor.py``.

A visitor has no password and no account anyone made: the server starts the session and
allocates the simulation. Nothing here creates, resets or names a sandbox namespace: the
server's sandbox manager allocates them, and ``api.sandbox`` reports them.

A simulation starts, patrols and stops in the background and in real time, so its waits allow
``slow_operation``. Nothing waits for the idle expiry, and the owner's own polling is no proof
of inactivity (issue 123).
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from http import HTTPStatus
from typing import Final

from tests.client.client import ApiSessions, SkyhaulApi, VisitorSession
from tests.client.models import SandboxState
from tests.infra.waiting import Waiter

LIVE: Final = frozenset({SandboxState.STARTING, SandboxState.RUNNING, SandboxState.STOPPING})
SETTLED_LOOKS: Final = 2
"""Reads of the same ended state, one after the other, that show nothing is on its way."""


class Visitors:
    """The visitors of one test. Each is new: a visit is never shared or reused."""

    def __init__(self, sessions: ApiSessions, waiter: Waiter, *, timeout: float) -> None:
        self._sessions = sessions
        self._waiter = waiter
        self._timeout = timeout
        self._made: list[Callable[[], None]] = []

    def new_api(self) -> VisitorSession:
        session = self._sessions.new_visitor()
        self.stop_at_the_end(
            partial(end_simulation, session.api, self._waiter, timeout=self._timeout)
        )
        return session

    def stop_at_the_end(self, end: Callable[[], None]) -> None:
        """``end`` runs with ``end_simulations``, when the test ends."""
        self._made.append(end)

    def end_simulations(self) -> None:
        """Stop what every visitor of the test still runs, also after a failure. All are
        tried; the failures are raised together. The contexts close afterwards, with the
        browser scope."""
        made, self._made = self._made, []
        failures: list[Exception] = []
        for end in made:
            _attempt(failures, end)
        if failures:
            raise ExceptionGroup("could not stop the visitors' simulations", failures)


def end_simulation(api: SkyhaulApi, waiter: Waiter, *, timeout: float) -> None:
    looks: list[str | None] = []

    def settle() -> bool:
        response = api.sandbox.current()
        current = None if response.status_code == HTTPStatus.NOT_FOUND else response.data
        if current is not None and current.state in LIVE:
            looks.clear()
            if current.state is not SandboxState.STOPPING:
                stop = api.sandbox.stop()
                assert stop.status_code in {HTTPStatus.ACCEPTED, HTTPStatus.NO_CONTENT}, (
                    f"the stop was refused: {stop}"
                )
            return False
        looks.append(None if current is None else current.namespace)
        return len(looks) >= SETTLED_LOOKS and len(set(looks[-SETTLED_LOOKS:])) == 1

    waiter.wait_until(
        settle,
        bool,
        description="the visitor's simulation to be over",
        timeout=timeout,
    )


def _attempt(failures: list[Exception], step: Callable[[], None]) -> None:
    try:
        step()
    except Exception as exc:
        failures.append(exc)
