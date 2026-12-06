from __future__ import annotations

from typing import ClassVar, Self

from playwright.sync_api import Locator, Page

from tests.infra.ui.panels.app_nav import AppNav


class BasePage:
    """A route that can be opened. Paths are relative to the context's base URL."""

    path: ClassVar[str]
    nav_label: ClassVar[str | None] = None
    """The text of this page's link in the top navigation, for the pages that have one."""

    def __init__(self, page: Page, nav: AppNav | None = None) -> None:
        """``nav`` is the app's top navigation, shared by the pages that have a link in it."""
        self._page = page
        self._nav = nav

    @property
    def nav(self) -> AppNav:
        if self._nav is None:
            raise ValueError(f"{type(self).__name__} has no top navigation")
        return self._nav

    def visit(self) -> None:
        """Go to the route and do not wait for the page: where the app may send the browser
        elsewhere, for example to the login form."""
        self._page.goto(self.path)

    def open(self, *, via_ui: bool = False) -> Self:
        """Go to the page and wait until it is ready to use. By default the browser is sent
        to the route. With ``via_ui`` it follows this page's link in the top navigation, as a
        user does: another page of the app must be open already."""
        if via_ui:
            if self._nav is None or self.nav_label is None:
                raise ValueError(f"{type(self).__name__} has no link in the top navigation")
            self._nav.open(self.nav_label)
        else:
            self.visit()
        self.wait_until_ready()
        return self

    def reload(self) -> Self:
        self._page.reload()
        self.wait_until_ready()
        return self

    @property
    def nav_link(self) -> Locator:
        """This page's link in the top navigation."""
        if self.nav_label is None:
            raise ValueError(f"{type(self).__name__} has no link in the top navigation")
        return self.nav.locators.link(self.nav_label)

    def identity(self) -> tuple[Locator, ...]:
        """What only this page shows (its heading, its main region): the page, not the one
        before it. What ``wait_until_ready`` waits for."""
        raise NotImplementedError

    def wait_until_ready(self) -> None:
        """Wait, with the context's timeout, until this page, and not the last one, is there."""
        for locator in self.identity():
            locator.wait_for()
