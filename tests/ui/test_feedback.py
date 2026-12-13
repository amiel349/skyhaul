"""Feedback from the header of the console (issue 230)."""

from __future__ import annotations

import uuid

from playwright.sync_api import expect

from tests.infra.api.models import StaffRole
from tests.infra.skyhaul import Skyhaul


class TestFeedback:
    def test_user_sends_feedback_from_the_header_and_the_admin_receives_it(
        self, skyhaul: Skyhaul
    ) -> None:
        # A user of the test's own: the per-user limit counts only what this test sends.
        sender = skyhaul.new_actor(StaffRole.VIEWER)
        marker = f"e2e-feedback-{uuid.uuid4().hex[:12]}"
        missions_page = sender.ui.missions.open()

        missions_page.feedback.send(4, f"The map is clear {marker}")

        expect(missions_page.feedback.locators.thanks).to_have_text("Thanks, sent.")
        (stored,) = skyhaul.api.feedback.matching(marker)
        assert (stored.rating, stored.message, stored.role) == (
            4,
            f"The map is clear {marker}",
            "viewer",
        )
