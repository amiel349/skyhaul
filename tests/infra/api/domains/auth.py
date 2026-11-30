from tests.infra.api.base import ApiBase
from tests.infra.api.models import LoginResult
from tests.infra.evidence.redaction import Secret


class AuthApi(ApiBase):
    def login(self, email: str, password: Secret) -> LoginResult:
        body = {"email": email, "password": password}
        return LoginResult.model_validate(self._post("/auth/login", body, expect=200))
