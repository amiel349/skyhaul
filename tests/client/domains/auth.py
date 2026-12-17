from tests.client.base import ApiBase
from tests.client.models import LoginResult, RefreshResult
from tests.client.redaction import Secret
from tests.client.routes import LOGIN, REFRESH_SESSION, START_VISITOR_SESSION


class AuthApi(ApiBase):
    def login(self, email: str, password: Secret) -> LoginResult:
        body = {"email": email, "password": password}
        return LoginResult.model_validate(self._post(LOGIN, body, expect=200))

    def start_visitor(self) -> LoginResult:
        return LoginResult.model_validate(self._post(START_VISITOR_SESSION, {}, expect=201))

    def refresh(self, refresh_token: Secret, csrf_token: Secret) -> RefreshResult:
        """As the browser asks: the refresh cookie, and the CSRF token in its header. It
        spends the refresh token."""
        headers = {
            "Cookie": Secret(f"skyhaul_refresh={refresh_token.reveal()}"),
            "X-CSRF-Token": csrf_token,
        }
        target = REFRESH_SESSION.target()
        answer = self._transport.request("POST", target, expect=200, secret_headers=headers)
        return RefreshResult.model_validate(answer)
