"""The API layer's own fixture, proved through the API: people sign in over HTTP with the
shared client, and a refusal is read as the client reads it (ADR 0028).

The permission matrix and the domains follow in phase 4; these are what that work stands on."""

from __future__ import annotations

from http import HTTPStatus

import pytest
from api_environment.skyhaul import Skyhaul
from skyhaul_fleet_core.models import Role

from tests.client.client import SkyhaulApi
from tests.client.redaction import Secret

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("role", [Role.ADMIN, Role.DISPATCHER, Role.VIEWER])
def test_a_staff_user_signs_in_through_the_api_with_their_role(
    skyhaul: Skyhaul, role: Role
) -> None:
    actor = skyhaul.new_actor(role)

    assert actor.user.role == role.value


def test_a_wrong_password_is_refused_with_invalid_credentials(
    skyhaul: Skyhaul, anonymous: SkyhaulApi
) -> None:
    email = skyhaul.seed.add_user(Role.VIEWER).email

    response = anonymous.auth.login(email, Secret("not-the-password-0"))

    assert response.status_code == HTTPStatus.UNAUTHORIZED
    assert response.error == "invalid_credentials"
