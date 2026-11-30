"""Staff sign in through the login form."""

from __future__ import annotations

from playwright.sync_api import expect

from tests.infra.api.models import StaffRole
from tests.infra.skyhaul import Skyhaul


def test_staff_sign_in_through_the_form_stay_signed_in_on_reload_and_sign_out(
    skyhaul: Skyhaul,
) -> None:
    clerk = skyhaul.new_actor(StaffRole.DISPATCHER)
    ui = skyhaul.signed_out_ui()  # records nothing, so a password may be typed

    ui.login.open().sign_in(clerk.credentials)

    expect(ui.fleet.user_menu.identity).to_contain_text(clerk.user.email)

    ui.fleet.reload()

    expect(ui.fleet.user_menu.identity).to_contain_text(clerk.user.email)

    ui.fleet.user_menu.sign_out()

    expect(ui.login.form).to_be_visible()
    # The session ended on the server too: going back finds no way in.
    ui.fleet.visit()
    expect(ui.login.form).to_be_visible()
