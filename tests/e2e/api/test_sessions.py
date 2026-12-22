"""Staff sessions across the deployed stack: what the server does when one session signs out.

The login form and the page after a sign-out are ``tests/e2e/ui/test_session.py``; here a session
is the two cookies a browser would hold, and the server is asked about them.
"""

from __future__ import annotations

from typing import NamedTuple

import pytest

from tests.client.client import Account
from tests.client.domains.auth import KeptSession
from tests.client.models import StaffRole
from tests.infra.actors import Actors
from tests.infra.skyhaul import Skyhaul


class TwoSessions(NamedTuple):
    """Two sessions of one user, each signed in on its own."""

    first: KeptSession
    second: KeptSession


class TestSignOut:
    @pytest.fixture(scope="class")
    @classmethod
    def clerk(cls, suite_actors: Actors) -> Account:
        return suite_actors.new(StaffRole.DISPATCHER)

    @pytest.fixture
    def two_sessions(self, skyhaul: Skyhaul, clerk: Account) -> TwoSessions:
        """New for every test: a refresh spends a session's token, and a sign-out ends it."""
        email, password = clerk.credentials.email, clerk.credentials.password
        return TwoSessions(
            skyhaul.sessions.start(email, password), skyhaul.sessions.start(email, password)
        )

    def test_signed_out_session_is_refused_by_the_server_and_audited_as_revoked(
        self, skyhaul: Skyhaul, two_sessions: TwoSessions
    ) -> None:
        skyhaul.sessions.end(two_sessions.first)

        refused = skyhaul.sessions.refresh(two_sessions.first)

        assert refused.refusal_id is not None, "the server still accepts the signed-out session"
        # The server answers every dead session alike: the audit log says it was revoked, and
        # not an unknown or an expired one.
        assert skyhaul.db.postgres.refresh_refusal_reason(refused.refusal_id) == "revoked"

    def test_sign_out_leaves_the_other_session_of_the_user_working(
        self, skyhaul: Skyhaul, two_sessions: TwoSessions
    ) -> None:
        skyhaul.sessions.end(two_sessions.first)

        assert skyhaul.sessions.refresh(two_sessions.second).accepted
