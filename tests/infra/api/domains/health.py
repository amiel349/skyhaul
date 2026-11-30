from tests.infra.api.base import ApiBase


class HealthApi(ApiBase):
    prefix = ""

    def check_ready(self) -> None:
        """Raises unless the database, Redis and the command publisher answer."""
        self._get("/readyz")
