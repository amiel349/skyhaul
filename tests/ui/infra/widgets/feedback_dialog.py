from __future__ import annotations

from playwright.sync_api import Locator


class FeedbackDialogLocators:
    def __init__(self, root: Locator) -> None:
        self._root = root

    def rating(self, stars: int) -> Locator:
        return self._root.get_by_role("button", name=str(stars), exact=True)

    @property
    def message(self) -> Locator:
        return self._root.get_by_label("Message", exact=True)

    @property
    def send_button(self) -> Locator:
        return self._root.get_by_role("button", name="Send", exact=True)


class FeedbackDialog:
    """The Send feedback dialog. A modal lies over the whole page, so the page creates it and
    hands it to the launcher that opens it."""

    def __init__(self, root: Locator) -> None:
        self.locators = FeedbackDialogLocators(root)

    def send(self, stars: int, message: str) -> None:
        self.locators.rating(stars).click()
        self.locators.message.fill(message)
        self.locators.send_button.click()
