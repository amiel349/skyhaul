from collections.abc import Mapping

from tests.client.base import ApiBase
from tests.client.models import StaffRole, User, UserPage
from tests.client.redaction import Secret
from tests.client.routes import CREATE_USER, GET_ME, LIST_USERS, UPDATE_USER


class UsersApi(ApiBase):
    def me(self) -> User:
        """The signed-in user, as the server sees them now."""
        return User.model_validate(self._get(GET_ME))

    def list(self, *, limit: int | None = None, cursor: str | None = None) -> UserPage:
        given = {"limit": limit, "cursor": cursor}
        query = {name: value for name, value in given.items() if value is not None}
        return UserPage.model_validate(self._get(LIST_USERS, query=query))

    def create(
        self,
        email: str,
        password: Secret,
        role: StaffRole,
        *,
        body: Mapping[str, object] | None = None,
    ) -> User:
        """``body``, when given, is merged over the one built from the arguments: a
        validation test's invalid field (``{"role": "visitor"}``)."""
        sent = {"email": email, "password": password, "role": role.value, **(body or {})}
        return User.model_validate(self._post(CREATE_USER, sent, expect=201))

    def update(
        self,
        user_id: str,
        *,
        role: StaffRole | None = None,
        is_active: bool | None = None,
        body: Mapping[str, object] | None = None,
    ) -> User:
        """Changes only what is given. ``body`` is merged over the rest, as in ``create``."""
        sent: dict[str, object] = {}
        if role is not None:
            sent["role"] = role.value
        if is_active is not None:
            sent["is_active"] = is_active
        sent.update(body or {})
        return User.model_validate(self._patch(UPDATE_USER, sent, user_id=user_id))

    def deactivate(self, user_id: str) -> User:
        """Users cannot be deleted; this is how a test user is retired."""
        return self.update(user_id, is_active=False)
