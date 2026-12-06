from __future__ import annotations

from typing import ClassVar, Self

from playwright.sync_api import Page

from tests.infra.ui.panels.app_nav import AppNav


class BasePage:
    """A route that can be opened. Paths are relative to the context's base URL."""

    path: ClassVar[str]
    nav_label: ClassVar[str | None] = None
    """The text of this page's link in the top navigation, for the pages that have one."""
    nav: AppNav
    """The top navigation, for the pages that have one."""

    def __init__(self, page: Page) -> None:
        self._page = page

    def visit(self) -> None:
        """Go to the route and do not wait for the page: where the app may send the browser
        elsewhere, for example to the login form."""
        self._page.goto(self.path)

    def open(self, *, via_ui: bool = False, assert_loaded: bool = True) -> Self:
        """Go to the page and wait until it is ready to use. By default the browser is sent
        to the route. With ``via_ui`` it follows this page's link in the top navigation, as a
        user does: another page of the app must be open already. Unless ``assert_loaded`` is
        false, the page's own ``assert_loaded`` then checks that it is really there."""
        if via_ui:
            if self.nav_label is None:
                raise ValueError(f"{type(self).__name__} has no link in the top navigation")
            self.nav.open(self.nav_label)
        else:
            self.visit()
        self.wait_until_ready()
        if assert_loaded:
            self.assert_loaded()
        return self

    def reload(self) -> Self:
        self._page.reload()
        self.wait_until_ready()
        return self

    def assert_loaded(self) -> None:
        """Expect what identifies this page (its heading, its main region). It waits, like
        ``expect``, and is the only kind of method of a page that asserts."""
        raise NotImplementedError

    def wait_until_ready(self) -> None:
        """Wait, with the context's timeout, for what every use of the page needs."""
        raise NotImplementedError
