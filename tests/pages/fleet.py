from playwright.sync_api import Page

from tests.components.marker import DroneMarker


class FleetPage:
    def __init__(self, page: Page) -> None:
        self.page = page

    def open(self) -> None:
        self.page.goto("/", wait_until="domcontentloaded", timeout=10_000)

    def marker(self, drone_id: str) -> DroneMarker:
        return DroneMarker(self.page, drone_id)
