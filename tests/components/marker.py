import re

from playwright.sync_api import Locator, Page


class DroneMarker:
    def __init__(self, page: Page, drone_id: str) -> None:
        self.label: Locator = page.get_by_test_id(f"fleet-marker-label-{drone_id}")


def latitude_text(value: float) -> re.Pattern[str]:
    """Match the coordinate with or without trailing decimal zeros."""
    return re.compile(rf"^{re.escape(str(value))}0*$")
