"""The API layer's own fixture, proved through the API: people sign in over HTTP with the
shared client, and a refusal is read as the client reads it (ADR 0028).

The permission matrix and the domains follow in phase 4; these are what that work stands on."""

from __future__ import annotations

import pytest
from skyhaul_fleet_core.models import Role
from stack_support import PASSWORD

from tests.client.client import Credentials
from tests.client.redaction import Secret
from tests.client.refusal import refused

from .conftest import Skyhaul

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("role", [Role.ADMIN, Role.DISPATCHER, Role.VIEWER])
def test_a_staff_user_signs_in_through_the_api_with_their_role(
    skyhaul: Skyhaul, role: Role
) -> None:
    actor = skyhaul.actor(role)

    assert actor.user.role == role.value


def test_a_wrong_password_is_refused_without_saying_which_part_was_wrong(
    skyhaul: Skyhaul,
) -> None:
    actor = skyhaul.actor(Role.VIEWER)
    wrong = Credentials(actor.credentials.email, Secret("not-the-password-0"))

    with refused(401, "invalid_credentials"):
        skyhaul.sessions.sign_in(wrong)


def test_the_client_log_never_holds_the_password(skyhaul: Skyhaul) -> None:
    skyhaul.actor(Role.ADMIN)

    assert PASSWORD not in skyhaul.log.text()
