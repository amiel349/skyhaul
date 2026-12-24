from typing import Any

from tests.client.answer import Request
from tests.client.base import ApiBase, operation
from tests.client.models import Health, Readiness
from tests.client.routes import HEALTHZ, READYZ


class HealthApi(ApiBase):
    @operation
    def check_ready(self) -> Request[None]:
        """Raises unless the database, Redis and the command publisher answer."""
        return Request(READYZ, _ignored)

    @operation
    def liveness(self) -> Request[Health]:
        return Request(HEALTHZ, Health.model_validate)

    @operation
    def readiness(self) -> Request[Readiness]:
        """Ready (200) or not (503): either way the answer names each dependency's check."""
        return Request(READYZ, Readiness.model_validate, success=frozenset({200, 503}))


def _ignored(body: Any) -> None:
    return None
