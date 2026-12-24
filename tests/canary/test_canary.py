"""The canary: it fails on purpose, to show what a failure leaves behind.

It is part of no normal run. ``make e2e CANARY=1`` runs it, and so does the E2E workflow when
a person starts it with the ``canary`` input. It does what a real test does, in the browser
and through the API, so its failure must leave a trace, a video, a screenshot and the service
log lines of its requests, and all of them must pass the upload gate.
"""

from __future__ import annotations

from http import HTTPStatus

import pytest
from playwright.sync_api import expect

from tests.e2e.ui.infra.facade import UiSkyhaul


class TestCanary:
    def test_canary_fails_on_purpose_after_commands_from_the_page_and_the_api(
        self, skyhaul: UiSkyhaul
    ) -> None:
        courier = skyhaul.drones.fake()
        dispatcher = skyhaul.dispatcher
        fleet_page = dispatcher.ui.fleet.open()
        fleet_page.fleet_list.row(courier.id).select()

        fleet_page.command_form.send("ARM")
        expect(fleet_page.command_log.latest.status.locators.text).to_have_attribute(
            "data-state", "ACKED"
        )
        response = dispatcher.api.drones.send(courier.id, "RETURN_HOME")
        assert response.status_code == HTTPStatus.ACCEPTED

        pytest.fail("canary: this test fails on purpose; check the artifacts it leaves")
