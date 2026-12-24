from collections.abc import Mapping

from tests.client.base import ApiBase
from tests.client.models import StaffRole, User, UserPage
from tests.client.redaction import Secret
from tests.client.response import ApiResponse
from tests.client.routes import CREATE_USER, GET_ME, LIST_USERS, UPDATE_USER


class UsersApi(ApiBase):
    def me(self) -> ApiResponse[User]:
        """The signed-in user, as the server sees them now."""
        return self._call(GET_ME, User)

    def list(self, *, limit: int | None = None, cursor: str | None = None) -> ApiResponse[UserPage]:
        given = {"limit": limit, "cursor": cursor}
        query = {name: value for name, value in given.items() if value is not None}
        return self._call(LIST_USERS, UserPage, query=query)

    def create(
        self,
        email: str,
        password: Secret,
        role: StaffRole,
        *,
        body: Mapping[str, object] | None = None,
    ) -> ApiResponse[User]:
        """``body``, when given, is merged over the one built from the arguments: a
        validation test's invalid field (``{"role": "visitor"}``)."""
        sent = {"email": email, "password": password, "role": role.value, **(body or {})}
        return self._call(CREATE_USER, User, body=sent)

    def update(
        self,
        user_id: str,
        *,
        role: StaffRole | None = None,
        is_active: bool | None = None,
        body: Mapping[str, object] | None = None,
    ) -> ApiResponse[User]:
        """Changes only what is given. ``body`` is merged over the rest, as in ``create``."""
        sent: dict[str, object] = {}
        if role is not None:
            sent["role"] = role.value
        if is_active is not None:
            sent["is_active"] = is_active
        sent.update(body or {})
        return self._call(UPDATE_USER, User, body=sent, user_id=user_id)

    def deactivate(self, user_id: str) -> ApiResponse[User]:
        """Users cannot be deleted; this is how a test user is retired."""
        return self._call(UPDATE_USER, User, body={"is_active": False}, user_id=user_id)
