"""The accounts behind the actors: signed-in users that tests act as, composed rather than
inherited. ``actor.py`` adds the per-test browser to one of these.

Three layers, each holding the one below:

- ``ActorFactory`` creates a new user through the admin API, signs it in, and retires it.
- ``SharedActors`` keeps one actor per role for a whole worker, created on first use.
- ``Actors`` is what one test sees: the worker's shared actors, plus the separate ones it
  asks for, which are retired when the test ends.

Every actor has its own token and transport, and the API accepts no cookie from the tests, so
using one actor never signs another out.

Visitors of the public demo will not be shared: they will be new for every test. They need
the visitor limits to be configurable first, so nothing here creates one yet.
"""

from __future__ import annotations

import itertools
import secrets
from collections.abc import Callable, Iterable
from http import HTTPStatus

from tests.client.client import Account, ApiSessions, Credentials
from tests.client.domains.users import UsersApi
from tests.client.models import StaffRole
from tests.client.redaction import Redactor


def _new_password() -> str:
    return secrets.token_urlsafe(24)


class ActorFactory:
    def __init__(
        self,
        users: UsersApi,
        sessions: ApiSessions,
        redactor: Redactor,
        tag: str,
        new_password: Callable[[], str] = _new_password,
    ) -> None:
        """``users`` is the bootstrap admin's. ``tag`` makes the emails unique across workers
        and runs."""
        self._users = users
        self._sessions = sessions
        self._redactor = redactor
        self._tag = tag
        self._new_password = new_password
        self._numbers = itertools.count(1)

    def create(self, role: StaffRole) -> Account:
        """A new user of ``role``, signed in."""
        email = f"{role.value}-{self._tag}-{next(self._numbers)}@e2e.example.com"
        password = self._redactor.secret(self._new_password())
        user = self._users.create(email, password, role).data
        try:
            return self._sessions.sign_in(Credentials(email, password))
        except Exception:
            # Nobody gets this actor, so nobody else would retire its user.
            self._deactivate(user.id)
            raise

    def retire(self, accounts: Iterable[Account]) -> None:
        """Deactivate their users. All are tried; the failures are raised together."""
        failures: list[Exception] = []
        for account in accounts:
            try:
                self._deactivate(account.user.id)
            except Exception as exc:
                failures.append(exc)
        if failures:
            raise ExceptionGroup("could not retire test users", failures)

    def _deactivate(self, user_id: str) -> None:
        response = self._users.deactivate(user_id)
        assert response.status_code == HTTPStatus.OK, f"user {user_id} stays active: {response}"


class SharedActors:
    """One actor per role per worker: one new user and one sign-in each."""

    def __init__(self, factory: ActorFactory) -> None:
        self._factory = factory
        self._by_role: dict[StaffRole, Account] = {}

    def get(self, role: StaffRole) -> Account:
        if role not in self._by_role:
            self._by_role[role] = self._factory.create(role)
        return self._by_role[role]

    def retire(self) -> None:
        accounts, self._by_role = list(self._by_role.values()), {}
        self._factory.retire(accounts)


class Actors:
    """The actors of one test, or the users one suite owns (``suite_actors``)."""

    def __init__(self, shared: SharedActors, factory: ActorFactory) -> None:
        self._shared = shared
        self._factory = factory
        self._separate: list[Account] = []

    def shared(self, role: StaffRole) -> Account:
        """The worker's actor of ``role``. Never sign it out or change its user."""
        return self._shared.get(role)

    def new(self, role: StaffRole) -> Account:
        """An account nobody else has, for tests that end or change a session."""
        account = self._factory.create(role)
        self._separate.append(account)
        return account

    def retire_new(self) -> None:
        """Retire the separate actors only; the shared ones stay."""
        accounts, self._separate = self._separate, []
        self._factory.retire(accounts)
