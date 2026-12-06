"""The anonymous visitor of the public demo, as a test acts as one.

A visitor has no password and no account anyone made: the app starts the session itself when
its page opens, and the server allocates the simulation. So the visitor actor gets only what
a person at the page has:

- ``ui``: a browser tab in a context of its own, never shared, never reused by a rerun.
- ``api``: the same session's access token, taken from what the browser received. No second
  login and no copied refresh cookie.

It has **no** simulator control handle, and nothing here creates, resets or names a sandbox
namespace: the server's sandbox manager allocates them, and ``api.sandbox`` reports them.

A simulation starts, patrols and stops in the background and in real time, so its waits allow
``slow_operation``. Nothing waits for the idle expiry, and the owner's own polling is no proof
of inactivity (issue 123).
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Final, Protocol

from tests.infra.api.client import ApiSessions, SkyhaulApi, VisitorSession
from tests.infra.api.models import Drone, Mission, MissionState, Sandbox, SandboxState, User
from tests.infra.missions import MissionWaits
from tests.infra.ui.actor_ui import ActorUi
from tests.infra.ui.scope import VisitorBrowser
from tests.infra.ui.visitor_access import VisitorAccess
from tests.infra.waiting import Waiter

LIVE: Final = frozenset({SandboxState.STARTING, SandboxState.RUNNING, SandboxState.STOPPING})
SETTLED_LOOKS: Final = 2
"""Reads of the same ended state, one after the other, that show nothing is on its way."""


class VisitorBrowsers(Protocol):
    """Where a visitor's tab comes from (``ui/scope.py``)."""

    def visitor(self) -> VisitorBrowser: ...


class Visitor:
    def __init__(
        self, browser: VisitorBrowser, api: SkyhaulApi, waiter: Waiter, *, timeout: float
    ) -> None:
        """``timeout`` is the limit of every wait for the simulation: a slow operation."""
        self._access: VisitorAccess = browser.access
        self._ui = browser.ui
        self._api = api
        self._waiter = waiter
        self._timeout = timeout
        self.missions = MissionWaits(api.missions, waiter, timeout=timeout)

    @property
    def ui(self) -> ActorUi:
        """The visitor's tab. ``ui.fleet.open()`` starts the session and the simulation."""
        return self._ui

    @property
    def api(self) -> SkyhaulApi:
        """The API as this visitor. Usable once the page is open."""
        return self._api

    @property
    def user(self) -> User:
        """The user the server made for this visit. Known once the page is open."""
        return self._access.user

    def wait_for_simulation(self, state: SandboxState, *, other_than: str | None = None) -> Sandbox:
        """Until the visitor's simulation is in ``state``; with ``other_than``, only one whose
        namespace is not that one (a restart's new run, never the one it replaced)."""
        found = self._waiter.wait_until(
            self._api.sandbox.current,
            lambda sandbox: _is(sandbox, state, other_than),
            description=f"the visitor's simulation to be {state}",
            timeout=self._timeout,
        )
        assert found is not None  # the condition holds only for a simulation
        return found

    def wait_until_patrolling(self, drone_id: str) -> Mission:
        """Until the drone's automatic patrol is ACTIVE. The drone has then taken its start
        commands, so a fault set up afterwards cannot be spent on one of them."""
        patrols = self._waiter.wait_until(
            lambda: [
                m
                for m in self._api.missions.list(drone_id=drone_id)
                if m.state is MissionState.ACTIVE
            ],
            bool,
            description=f"the patrol of {drone_id} to be {MissionState.ACTIVE}",
            timeout=self._timeout,
        )
        return patrols[0]

    def wait_until_live(self, drone_id: str) -> Drone:
        """Until the API shows the drone's state: its telemetry is flowing."""
        return self._waiter.wait_until(
            lambda: self._api.drones.get(drone_id),
            lambda drone: drone.state is not None and drone.state.flight_state is not None,
            description=f"the first telemetry of {drone_id}",
            timeout=self._timeout,
        )

    def end_simulation(self) -> None:
        """Until nothing of this visitor is live: stop what runs through the visitor's own API
        and wait for it to end. Idempotent: nothing to do when the page was never opened.

        A stop answers at once and the simulation is STOPPING until the simulator is reset. And
        a start or a restart that the browser sent may still be on its way: a restart stops the
        old run inside its request and only then adds the new one, so a stop sent in between
        finds nothing, or the old run, and the new run appears after it. So the visitor counts
        as finished only when the same ended simulation, or none, is read twice in a row."""
        if not self._access.entered:
            return
        _end_simulation(self._api, self._waiter, timeout=self._timeout)


class Visitors:
    """The visitors of one test. Each is new: a visit is never shared or reused."""

    def __init__(
        self, browsers: VisitorBrowsers, sessions: ApiSessions, waiter: Waiter, *, timeout: float
    ) -> None:
        self._browsers = browsers
        self._sessions = sessions
        self._waiter = waiter
        self._timeout = timeout
        self._made: list[Callable[[], None]] = []

    def new(self) -> Visitor:
        browser = self._browsers.visitor()
        api = self._sessions.acting_with(browser.access)
        visitor = Visitor(browser, api, self._waiter, timeout=self._timeout)
        self._made.append(visitor.end_simulation)
        return visitor

    def new_api(self) -> VisitorSession:
        session = self._sessions.new_visitor()
        self._made.append(
            partial(_end_simulation, session.api, self._waiter, timeout=self._timeout)
        )
        return session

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


def _end_simulation(api: SkyhaulApi, waiter: Waiter, *, timeout: float) -> None:
    looks: list[str | None] = []

    def settle() -> bool:
        current = api.sandbox.current()
        if current is not None and current.state in LIVE:
            looks.clear()
            if current.state is not SandboxState.STOPPING:
                api.sandbox.stop()
            return False
        looks.append(None if current is None else current.namespace)
        return len(looks) >= SETTLED_LOOKS and len(set(looks[-SETTLED_LOOKS:])) == 1

    waiter.wait_until(
        settle,
        bool,
        description="the visitor's simulation to be over",
        timeout=timeout,
    )


def _is(sandbox: Sandbox | None, state: SandboxState, other_than: str | None) -> bool:
    return sandbox is not None and sandbox.state is state and sandbox.namespace != other_than


def _attempt(failures: list[Exception], step: Callable[[], None]) -> None:
    try:
        step()
    except Exception as exc:
        failures.append(exc)
