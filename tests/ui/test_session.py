"""A staff member's session: signing in, staying signed in, signing out."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.infra.actors import Actors
from tests.infra.api.client import Account
from tests.infra.api.models import StaffRole
from tests.infra.skyhaul import Skyhaul


class TestStaffSession:
    """One clerk for the class. Each test opens a session of its own, so signing out in one
    ends nothing in another."""

    @pytest.fixture(scope="class")
    @classmethod
    def clerk(cls, suite_actors: Actors) -> Account:
        return suite_actors.new(StaffRole.DISPATCHER)

    def test_staff_sign_in_through_the_form_and_reach_the_live_fleet(
        self, skyhaul: Skyhaul, clerk: Account
    ) -> None:
        ui = skyhaul.signed_out_ui()  # records nothing, so a password may be typed

        ui.login.open().sign_in(clerk.credentials)

        expect(ui.fleet.user_menu.locators.identity).to_contain_text(clerk.user.email)
        expect(ui.fleet.locators.live_connection).to_be_visible()

    def test_signed_in_staff_stay_signed_in_after_a_reload(
        self, skyhaul: Skyhaul, clerk: Account
    ) -> None:
        fleet_page = skyhaul.as_user(clerk).ui.fleet.open()

        fleet_page.reload()

        expect(fleet_page.user_menu.locators.identity).to_contain_text(clerk.user.email)

    def test_sign_out_ends_the_session_so_the_fleet_asks_for_a_sign_in(
        self, skyhaul: Skyhaul, clerk: Account
    ) -> None:
        ui = skyhaul.as_user(clerk).ui
        ui.fleet.open()

        ui.fleet.user_menu.sign_out()

        expect(ui.login.locators.form).to_be_visible()
        # The session ended on the server too: going back finds no way in.
        ui.fleet.visit()
        expect(ui.login.locators.form).to_be_visible()
