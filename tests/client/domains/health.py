from tests.client.base import ApiBase
from tests.client.models import Health, Readiness
from tests.client.routes import HEALTHZ, READYZ


class HealthApi(ApiBase):
    def check_ready(self) -> None:
        """Raises unless the database, Redis and the command publisher answer."""
        self._get(READYZ)

    def liveness(self) -> Health:
        return Health.model_validate(self._get(HEALTHZ))

    def readiness(self) -> Readiness:
        """Ready (200) or not (503): either way the answer names each dependency's check."""
        return Readiness.model_validate(self._get(READYZ, expect=(200, 503)))
