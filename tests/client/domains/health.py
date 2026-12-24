from http import HTTPStatus

from tests.client.base import ApiBase
from tests.client.models import Health, Readiness
from tests.client.response import ApiResponse
from tests.client.routes import HEALTHZ, READYZ


class HealthApi(ApiBase):
    def liveness(self) -> ApiResponse[Health]:
        return self._call(HEALTHZ, Health)

    def readiness(self) -> ApiResponse[Readiness]:
        """Ready (200) or not (503): either way the answer names each dependency's check."""
        return self._call(
            READYZ, Readiness, success=frozenset({HTTPStatus.OK, HTTPStatus.SERVICE_UNAVAILABLE})
        )
