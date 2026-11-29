"""``GET /healthz`` is public and reveals nothing (#24)."""

from __future__ import annotations

import pytest
from api_support.skyhaul_client import SkyhaulClient


@pytest.mark.parametrize("versioned", [False, True], ids=["unversioned", "versioned"])
def test_healthz_answers_200_without_auth_and_without_secrets(
    client: SkyhaulClient, versioned: bool
) -> None:
    response = client.health.liveness(versioned=versioned)

    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}
