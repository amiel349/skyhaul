from __future__ import annotations

from typing import ClassVar

from playwright.sync_api import Locator, Page

from tests.infra.api.client import Credentials
from tests.infra.ui.pages.base import BasePage


class PasswordInRecordingError(Exception):
    """A test tried to type a password in a browser that records evidence."""


class LoginPage(BasePage):
    path: ClassVar[str] = "/login"

    def __init__(self, page: Page, *, may_type_password: bool) -> None:
        """``may_type_password`` is true only in a browser that records nothing: a trace keeps
        every typed value, and a video shows the typing."""
        super().__init__(page)
        self._may_type_password = may_type_password

    @property
    def form(self) -> Locator:
        return self._page.get_by_test_id("login-form")

    @property
    def error(self) -> Locator:
        return self._page.get_by_test_id("login-error")

    def wait_until_ready(self) -> None:
        self.form.wait_for()

    def sign_in(self, credentials: Credentials) -> None:
        """Fill in the form and submit it. What happens next is for the test to assert."""
        if not self._may_type_password:
            raise PasswordInRecordingError(
                "this browser records evidence: type passwords only in skyhaul.signed_out_ui()"
            )
        self.form.get_by_label("Email", exact=True).fill(credentials.email)
        self.form.get_by_label("Password", exact=True).fill(credentials.password.reveal())
        self.form.get_by_role("button", name="Sign in", exact=True).click()
