from werkzeug.test import TestResponse

from api_support.base import ApiBase


class HealthApi(ApiBase):
    def liveness(self, *, versioned: bool = False) -> TestResponse:
        return self._probe("/healthz", versioned)

    def readiness(self, *, versioned: bool = False) -> TestResponse:
        return self._probe("/readyz", versioned)

    def _probe(self, path: str, versioned: bool) -> TestResponse:
        return self._connection.request("GET", (self.prefix if versioned else "") + path)
