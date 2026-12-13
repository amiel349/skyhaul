from __future__ import annotations

from playwright.sync_api import Locator

from tests.infra.ui.widgets.feedback_dialog import FeedbackDialog


class FeedbackLauncherLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    @property
    def open_button(self) -> Locator:
        return self._root.get_by_role("button", name="Send feedback", exact=True)

    @property
    def thanks(self) -> Locator:
        """Says "Thanks, sent." for a few seconds after a send."""
        return self._root.get_by_test_id("feedback-thanks")


class FeedbackLauncher:
    """Send feedback, in the top bar of every signed-in page. ``root`` is the top bar."""

    def __init__(self, root: Locator, dialog: FeedbackDialog) -> None:
        self.locators = FeedbackLauncherLocators(root)
        self._dialog = dialog

    def send(self, stars: int, message: str) -> None:
        self.locators.open_button.click()
        self._dialog.send(stars, message)
