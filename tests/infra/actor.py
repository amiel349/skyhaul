"""An actor: one signed-in user, as one test acts through it."""

from __future__ import annotations

from tests.infra.api.client import Account, Credentials, SkyhaulApi
from tests.infra.api.models import User
from tests.infra.api.transport import TokenSource


class Actor:
    """``api`` calls the fleet API as this user. In tests/ui the actor is a ``UiActor``,
    with a browser tab too (``tests/ui/infra/actor.py``)."""

    def __init__(self, account: Account) -> None:
        self._account = account

    @property
    def user(self) -> User:
        return self._account.user

    @property
    def api(self) -> SkyhaulApi:
        return self._account.api

    @property
    def credentials(self) -> Credentials:
        """For the login form. The password stays a ``Secret``."""
        return self._account.credentials

    @property
    def token(self) -> TokenSource:
        """For ``skyhaul.events``, which hears what this user is sent."""
        return self._account.token
