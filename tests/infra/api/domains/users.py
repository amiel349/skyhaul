from tests.infra.api.base import ApiBase
from tests.infra.api.models import StaffRole, User
from tests.infra.artifacts.redaction import Secret


class UsersApi(ApiBase):
    def create(self, email: str, password: Secret, role: StaffRole) -> User:
        body = {"email": email, "password": password, "role": role.value}
        return User.model_validate(self._post("/users", body, expect=201))

    def deactivate(self, user_id: str) -> User:
        """Users cannot be deleted; this is how a test user is retired."""
        return User.model_validate(self._patch(f"/users/{user_id}", {"is_active": False}))
