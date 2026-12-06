from tests.infra.api.base import ApiBase
from tests.infra.api.models import LoginResult, RefreshResult
from tests.infra.artifacts.redaction import Secret


class AuthApi(ApiBase):
    def login(self, email: str, password: Secret) -> LoginResult:
        body = {"email": email, "password": password}
        return LoginResult.model_validate(self._post("/auth/login", body, expect=200))

    def start_visitor(self) -> LoginResult:
        return LoginResult.model_validate(self._post("/auth/visitor", {}, expect=201))

    def refresh(self, refresh_token: Secret, csrf_token: Secret) -> RefreshResult:
        """As the browser asks: the refresh cookie, and the CSRF token in its header. It
        spends the refresh token."""
        headers = {
            "Cookie": Secret(f"skyhaul_refresh={refresh_token.reveal()}"),
            "X-CSRF-Token": csrf_token,
        }
        answer = self._transport.request(
            "POST", self.prefix + "/auth/refresh", expect=200, secret_headers=headers
        )
        return RefreshResult.model_validate(answer)
