from __future__ import annotations

from typing import ClassVar, Self

from playwright.sync_api import Page


class BasePage:
    """A route that can be opened. Paths are relative to the context's base URL."""

    path: ClassVar[str]

    def __init__(self, page: Page) -> None:
        self._page = page

    def visit(self) -> None:
        """Go to the route and do not wait for the page: where the app may send the browser
        elsewhere, for example to the login form."""
        self._page.goto(self.path)

    def open(self) -> Self:
        """Go to the route and wait until the page is ready to use."""
        self.visit()
        self.wait_until_ready()
        return self

    def reload(self) -> Self:
        self._page.reload()
        self.wait_until_ready()
        return self

    def wait_until_ready(self) -> None:
        """Wait, with the context's timeout, for what every use of the page needs."""
        raise NotImplementedError
