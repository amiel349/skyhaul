from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from playwright.sync_api import BrowserContext

from tests.pages.fleet import FleetPage


@dataclass
class DispatcherTab:
    fleet: FleetPage
    access_token: str = field(repr=False)


@contextmanager
def open_dispatcher_fleet(context: BrowserContext) -> Iterator[DispatcherTab]:
    """A new tab restores its own in-memory access token using the worker's live cookies."""
    page = context.new_page()
    try:
        fleet = FleetPage(page)
        with page.expect_response("**/api/v1/auth/refresh", timeout=10_000) as refreshed:
            fleet.open()
        response = refreshed.value
        if response.status != 200:
            raise RuntimeError(f"Dispatcher tab refresh returned HTTP {response.status}")
        yield DispatcherTab(fleet, response.json()["access_token"])
    finally:
        page.close()
