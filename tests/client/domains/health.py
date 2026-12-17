from tests.client.base import ApiBase
from tests.client.routes import READYZ


class HealthApi(ApiBase):
    def check_ready(self) -> None:
        """Raises unless the database, Redis and the command publisher answer."""
        self._get(READYZ)
