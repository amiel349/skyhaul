from __future__ import annotations

from typing import ClassVar

from playwright.sync_api import Locator, Page, expect

from tests.infra.api.client import Credentials
from tests.infra.ui.pages.base import BasePage


class PasswordInRecordingError(Exception):
    """A test tried to type a password in a browser that records artifacts."""


class LoginPageLocators:
    def __init__(self, page: Page) -> None:
        self._page = page

    @property
    def form(self) -> Locator:
        return self._page.get_by_test_id("login-form")

    @property
    def email(self) -> Locator:
        return self.form.get_by_label("Email", exact=True)

    @property
    def password(self) -> Locator:
        return self.form.get_by_label("Password", exact=True)

    @property
    def submit_button(self) -> Locator:
        return self.form.get_by_role("button", name="Sign in", exact=True)


class LoginPage(BasePage):
    path: ClassVar[str] = "/login"

    def __init__(self, page: Page, *, may_type_password: bool) -> None:
        """``may_type_password`` is true only in a browser that records nothing: a trace keeps
        every typed value, and a video shows the typing."""
        super().__init__(page)
        self.locators = LoginPageLocators(page)
        self._may_type_password = may_type_password

    def wait_until_ready(self) -> None:
        self.locators.form.wait_for()

    def assert_loaded(self) -> None:
        expect(self.locators.form).to_be_visible()

    def sign_in(self, credentials: Credentials) -> None:
        """Fill in the form and submit it. What happens next is for the test to assert."""
        if not self._may_type_password:
            raise PasswordInRecordingError(
                "this browser records artifacts: type passwords only in skyhaul.signed_out_ui()"
            )
        self.locators.email.fill(credentials.email)
        self.locators.password.fill(credentials.password.reveal())
        self.locators.submit_button.click()
