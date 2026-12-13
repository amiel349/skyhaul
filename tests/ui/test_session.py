"""A staff member's session: signing in, staying signed in, signing out."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from tests.infra.actors import Actors
from tests.infra.api.client import Account
from tests.infra.api.models import StaffRole
from tests.ui.infra.facade import UiSkyhaul


class TestStaffSession:
    """One clerk for the class. Each test opens a session of its own, so signing out in one
    ends nothing in another."""

    @pytest.fixture(scope="class")
    @classmethod
    def clerk(cls, suite_actors: Actors) -> Account:
        return suite_actors.new(StaffRole.DISPATCHER)

    def test_staff_sign_in_through_the_form_and_reach_the_live_fleet(
        self, skyhaul: UiSkyhaul, clerk: Account
    ) -> None:
        ui = skyhaul.signed_out_ui()  # records nothing, so a password may be typed

        ui.login.open().sign_in(clerk.credentials)

        ui.fleet.user_menu.open()
        expect(ui.fleet.user_menu.locators.identity).to_contain_text(clerk.user.email)
        expect(ui.fleet.locators.live_connection).to_be_visible()

    def test_signed_in_staff_stay_signed_in_after_a_reload(
        self, skyhaul: UiSkyhaul, clerk: Account
    ) -> None:
        fleet_page = skyhaul.as_user(clerk).ui.fleet.open()

        fleet_page.reload()

        fleet_page.user_menu.open()
        expect(fleet_page.user_menu.locators.identity).to_contain_text(clerk.user.email)

    def test_sign_out_ends_that_session_on_the_server_and_no_other_of_the_user(
        self, skyhaul: UiSkyhaul, clerk: Account
    ) -> None:
        ui = skyhaul.as_user(clerk).ui
        ui.fleet.open()
        elsewhere = skyhaul.as_user(clerk).ui
        elsewhere.fleet.open()
        # Copies taken while both sessions work: signing out clears the browser's own.
        signed_out = ui.keep_session()
        still_signed_in = elsewhere.keep_session()

        ui.fleet.user_menu.sign_out()

        expect(ui.login.locators.form).to_be_visible()
        # With sandboxes on, a stranger at "/" becomes a visitor. A signed-in browser is sent
        # from the login page to the fleet, so the form shows only if the session is gone.
        ui.login.visit()
        expect(ui.login.locators.form).to_be_visible()
        # A browser that only forgot its cookies would pass all of the above.
        refused = skyhaul.sessions.refresh(signed_out)
        assert refused.refusal_id is not None, "the server still accepts the signed-out session"
        assert skyhaul.db.postgres.refresh_refusal_reason(refused.refusal_id) == "revoked"
        # The control: the same question about the session nobody signed out.
        assert skyhaul.sessions.refresh(still_signed_in).accepted
