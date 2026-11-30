"""The staff users of one xdist worker: created on first use, one sign-in each."""

from __future__ import annotations

import secrets
from collections.abc import Callable

from tests.infra.api.client import ApiSessions, Credentials, SkyhaulApi
from tests.infra.api.models import StaffRole
from tests.infra.evidence.redaction import Redactor


def _new_password() -> str:
    return secrets.token_urlsafe(24)


class StaffUsers:
    def __init__(
        self,
        bootstrap: SkyhaulApi,
        sessions: ApiSessions,
        redactor: Redactor,
        tag: str,
        new_password: Callable[[], str] = _new_password,
    ) -> None:
        """``bootstrap`` is the admin that creates the users. ``tag`` makes their emails unique
        across workers and runs."""
        self._bootstrap = bootstrap
        self._sessions = sessions
        self._redactor = redactor
        self._tag = tag
        self._new_password = new_password
        self._signed_in: dict[StaffRole, SkyhaulApi] = {}
        self._created: list[str] = []

    def api_for(self, role: StaffRole) -> SkyhaulApi:
        if role not in self._signed_in:
            email = f"{role.value}-{self._tag}@e2e.example.com"
            password = self._redactor.secret(self._new_password())
            self._created.append(self._bootstrap.users.create(email, password, role).id)
            self._signed_in[role] = self._sessions.sign_in(Credentials(email, password))
        return self._signed_in[role]

    def retire(self) -> None:
        """Deactivate every user this worker created. All are tried; failures are raised."""
        failures: list[Exception] = []
        for user_id in self._created:
            try:
                self._bootstrap.users.deactivate(user_id)
            except Exception as exc:
                failures.append(exc)
        self._created.clear()
        self._signed_in.clear()
        if failures:
            raise ExceptionGroup("could not deactivate the worker's test users", failures)
