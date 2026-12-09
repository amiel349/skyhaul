"""The visitor's chat drawer and its confirmation control."""

from playwright.sync_api import Locator


class CopilotPanelLocators:
    def __init__(self, root: Locator, launcher: Locator) -> None:
        self._root = root
        self._launcher = launcher

    @property
    def launcher(self) -> Locator:
        """The "Ask SkyhaulAI" button in the top bar, on every page. Icon-only on a narrow
        screen, with the same name."""
        return self._launcher

    @property
    def age_notice(self) -> Locator:
        return self._root.get_by_role("checkbox", name="18 or older", exact=False)

    @property
    def message(self) -> Locator:
        return self._root.get_by_role("textbox", name="Message", exact=True)

    @property
    def send(self) -> Locator:
        return self._root.get_by_role("button", name="Send", exact=True)

    @property
    def confirm(self) -> Locator:
        proposal = self._root.get_by_role("region", name="Proposed steps", exact=True)
        return proposal.get_by_role("button", name="Confirm", exact=True)

    @property
    def close(self) -> Locator:
        return self._root.get_by_role("button", name="Close chat", exact=True)


class CopilotPanel:
    """``root`` is the chat drawer, ``launcher`` the top bar's button that opens it."""

    def __init__(self, root: Locator, launcher: Locator) -> None:
        self.locators = CopilotPanelLocators(root, launcher)

    def open(self) -> None:
        self.locators.launcher.click()

    def accept_notice(self) -> None:
        self.locators.age_notice.check()

    def send(self, message: str) -> None:
        self.locators.message.fill(message)
        self.locators.send.click()

    def confirm(self) -> None:
        self.locators.confirm.click()

    def close(self) -> None:
        self.locators.close.click()
