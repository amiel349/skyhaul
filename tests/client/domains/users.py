from collections.abc import Mapping

from tests.client.answer import Request
from tests.client.base import ApiBase, operation
from tests.client.models import StaffRole, User, UserPage
from tests.client.redaction import Secret
from tests.client.routes import CREATE_USER, GET_ME, LIST_USERS, UPDATE_USER


class UsersApi(ApiBase):
    @operation
    def me(self) -> Request[User]:
        """The signed-in user, as the server sees them now."""
        return Request(GET_ME, User.model_validate)

    @operation
    def list(self, *, limit: int | None = None, cursor: str | None = None) -> Request[UserPage]:
        given = {"limit": limit, "cursor": cursor}
        query = {name: value for name, value in given.items() if value is not None}
        return Request(LIST_USERS, UserPage.model_validate, query=query)

    @operation
    def create(
        self,
        email: str,
        password: Secret,
        role: StaffRole,
        *,
        body: Mapping[str, object] | None = None,
    ) -> Request[User]:
        """``body``, when given, is merged over the one built from the arguments: a
        validation test's invalid field (``{"role": "visitor"}``)."""
        sent = {"email": email, "password": password, "role": role.value, **(body or {})}
        return Request(CREATE_USER, User.model_validate, frozenset({201}), body=sent)

    @operation
    def update(
        self,
        user_id: str,
        *,
        role: StaffRole | None = None,
        is_active: bool | None = None,
        body: Mapping[str, object] | None = None,
    ) -> Request[User]:
        """Changes only what is given. ``body`` is merged over the rest, as in ``create``."""
        sent: dict[str, object] = {}
        if role is not None:
            sent["role"] = role.value
        if is_active is not None:
            sent["is_active"] = is_active
        sent.update(body or {})
        return _update(user_id, sent)

    @operation
    def deactivate(self, user_id: str) -> Request[User]:
        """Users cannot be deleted; this is how a test user is retired."""
        return _update(user_id, {"is_active": False})


def _update(user_id: str, body: Mapping[str, object]) -> Request[User]:
    return Request(UPDATE_USER, User.model_validate, params={"user_id": user_id}, body=body)
