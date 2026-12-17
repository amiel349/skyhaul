from tests.client.base import ApiBase
from tests.client.models import StaffRole, User
from tests.client.redaction import Secret
from tests.client.routes import CREATE_USER, UPDATE_USER


class UsersApi(ApiBase):
    def create(self, email: str, password: Secret, role: StaffRole) -> User:
        body = {"email": email, "password": password, "role": role.value}
        return User.model_validate(self._post(CREATE_USER, body, expect=201))

    def deactivate(self, user_id: str) -> User:
        """Users cannot be deleted; this is how a test user is retired."""
        return User.model_validate(self._patch(UPDATE_USER, {"is_active": False}, user_id=user_id))
