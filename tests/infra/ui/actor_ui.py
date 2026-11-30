from __future__ import annotations

from playwright.sync_api import Page

from tests.infra.ui.pages.fleet import FleetPage
from tests.infra.ui.pages.login import LoginPage


class ActorUi:
    """The app in one browser tab: its pages. ``skyhaul.ui`` and every actor's ``.ui`` is
    one of these."""

    def __init__(self, page: Page, *, may_type_password: bool) -> None:
        self.fleet = FleetPage(page)
        self.login = LoginPage(page, may_type_password=may_type_password)
