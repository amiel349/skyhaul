"""The browser tabs of one test: one per actor it uses, closed when it ends."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from tests.infra.api.client import Account
from tests.infra.api.models import StaffRole
from tests.infra.ui.actor_ui import ActorUi
from tests.infra.ui.sessions import BrowserSession, RoleSessions, SessionFactory, Tab


@dataclass(frozen=True)
class _Open:
    session: BrowserSession
    tab: Tab
    shared_as: StaffRole | None
    """The role whose worker-lived context this is; None for a context of this test only."""


class BrowserScope:
    def __init__(self, roles: RoleSessions, factory: SessionFactory) -> None:
        self._roles = roles
        self._factory = factory
        self._open: list[_Open] = []

    def signed_in(self, account: Account, shared_as: StaffRole | None) -> ActorUi:
        """A new tab signed in as ``account``: in the worker's context of ``shared_as``, or
        else in a context of its own."""
        if shared_as is None:
            session = self._factory.signed_in(account.credentials)
        else:
            session = self._roles.get(shared_as, account.credentials)
        return self._new_ui(session, shared_as)

    def signed_out(self) -> ActorUi:
        """A new tab with no session, in a context that records nothing."""
        return self._new_ui(self._factory.signed_out(), None)

    def close(self, *, failed: bool) -> None:
        """Close the tabs and this test's own contexts. A shared context stays open, unless
        the test failed. Every step runs; what went wrong is raised together."""
        opened, self._open = self._open, []
        failures: list[Exception] = []
        for item in opened:
            _attempt(failures, item.tab.close)
            if item.shared_as is None:
                _attempt(failures, item.session.close)
            elif failed:
                _attempt(failures, partial(self._roles.discard, item.shared_as))
        if failures:
            raise ExceptionGroup("closing the browser tabs failed", failures)

    def _new_ui(self, session: BrowserSession, shared_as: StaffRole | None) -> ActorUi:
        try:
            tab = session.new_tab()
        except Exception:
            if shared_as is None:
                session.close()
            raise
        self._open.append(_Open(session, tab, shared_as))
        return ActorUi(tab.page, may_type_password=not session.recorded)


def _attempt(failures: list[Exception], step: Callable[[], None]) -> None:
    try:
        step()
    except Exception as exc:
        failures.append(exc)
