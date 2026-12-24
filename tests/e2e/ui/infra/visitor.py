"""The anonymous visitor of the public demo, in a browser tab of its own.

The visitor gets only what a person at the page has:

- ``ui``: a browser tab in a context of its own, never shared, never reused by a rerun.
- ``api``: the same session's access token, taken from what the browser received. No second
  login and no copied refresh cookie.

It has **no** simulator control handle (``tests/infra/visitor.py``).
"""

from __future__ import annotations

from http import HTTPStatus
from typing import Protocol

from tests.client.client import ApiSessions, SkyhaulApi
from tests.client.models import Drone, Mission, MissionState, Sandbox, SandboxState, User
from tests.client.response import ApiResponse
from tests.e2e.ui.infra.actor_ui import ActorUi
from tests.e2e.ui.infra.scope import VisitorBrowser
from tests.e2e.ui.infra.visitor_access import VisitorAccess
from tests.infra.missions import MissionWaits
from tests.infra.visitor import Visitors, end_simulation
from tests.infra.waiting import Waiter


class VisitorBrowsers(Protocol):
    """Where a visitor's tab comes from (``scope.py``)."""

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
            lambda response: _is(response, state, other_than),
            description=f"the visitor's simulation to be {state}",
            timeout=self._timeout,
        )
        return found.data

    def wait_until_patrolling(self, drone_id: str) -> Mission:
        """Until the drone's automatic patrol is ACTIVE. The drone has then taken its start
        commands, so a fault set up afterwards cannot be spent on one of them."""
        patrols = self._waiter.wait_until(
            lambda: [
                m
                for m in self._api.missions.list(drone_id=drone_id).data.items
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
            lambda: self._api.drones.get(drone_id).data,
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
        end_simulation(self._api, self._waiter, timeout=self._timeout)


class UiVisitors(Visitors):
    """The visitors of one test, also in a browser."""

    def __init__(
        self, browsers: VisitorBrowsers, sessions: ApiSessions, waiter: Waiter, *, timeout: float
    ) -> None:
        super().__init__(sessions, waiter, timeout=timeout)
        self._browsers = browsers
        self._ui_sessions = sessions
        self._ui_waiter = waiter
        self._ui_timeout = timeout

    def new(self) -> Visitor:
        browser = self._browsers.visitor()
        api = self._ui_sessions.acting_with(browser.access)
        visitor = Visitor(browser, api, self._ui_waiter, timeout=self._ui_timeout)
        self.stop_at_the_end(visitor.end_simulation)
        return visitor


def _is(response: ApiResponse[Sandbox], state: SandboxState, other_than: str | None) -> bool:
    if response.status_code == HTTPStatus.NOT_FOUND:  # no simulation yet
        return False
    sandbox = response.data
    return sandbox.state is state and sandbox.namespace != other_than
