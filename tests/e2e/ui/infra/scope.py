"""The browser tabs of one test: one per actor it uses, closed when it ends."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Final

from tests.client.client import Account
from tests.client.models import StaffRole
from tests.e2e.ui.infra.actor_ui import ActorUi
from tests.e2e.ui.infra.browser_artifacts import BrowserArtifacts, TabRecording
from tests.e2e.ui.infra.sessions import BrowserSession, RoleSessions, SessionFactory, Tab
from tests.e2e.ui.infra.visitor_access import VisitorAccess


@dataclass(frozen=True)
class _Open:
    session: BrowserSession
    tab: Tab
    recording: TabRecording
    shared_as: StaffRole | None
    """The role whose worker-lived context this is; None for a context of this test only."""


VISITOR_LOG_WITHHELD: Final = (
    "the credentials a visitor was given could not be read in full, so a value of them "
    "may be in what the browser reported"
)


@dataclass(frozen=True)
class VisitorBrowser:
    ui: ActorUi
    access: VisitorAccess


class BrowserScope:
    def __init__(
        self, roles: RoleSessions, factory: SessionFactory, artifacts: BrowserArtifacts
    ) -> None:
        self._roles = roles
        self._factory = factory
        self._artifacts = artifacts
        self._open: list[_Open] = []
        self._visitors: list[VisitorAccess] = []
        self._names: Counter[str] = Counter()

    def signed_in(self, account: Account, shared_as: StaffRole | None) -> ActorUi:
        """A new tab signed in as ``account``: in the worker's context of ``shared_as``, or
        else in a context of its own."""
        if shared_as is None:
            session = self._factory.signed_in(account.credentials)
        else:
            session = self._roles.get(shared_as, account.credentials)
        tab = shared_as.value if shared_as else f"new-{account.user.role}"
        return self._new_ui(session, shared_as, tab)

    def signed_out(self) -> ActorUi:
        """A new tab with no session, in a context that records nothing."""
        return self._new_ui(self._factory.signed_out(), None, "signed-out")

    def visitor(self) -> VisitorBrowser:
        """A new tab in a new context of its own with no session. Opening the fleet page makes
        the app start the visitor's session. The context records no trace, video or
        screenshot, and is closed with the test."""
        session, access = self._factory.visitor()
        ui = self._new_ui(session, None, "visitor", may_type_password=False)
        self._visitors.append(access)
        return VisitorBrowser(ui, access)

    def close(self, *, failed: bool) -> None:
        """Close the tabs and this test's own contexts, and keep their artifacts if the test
        failed. A shared context stays open, unless the test failed. Every step runs; what
        went wrong is raised together."""
        opened, self._open = self._open, []
        failures: list[Exception] = []
        # Every screenshot first: closing one tab must not change what another shows.
        for item in opened:
            _attempt(failures, partial(item.recording.before_close, keep=failed))
        for item in opened:
            _attempt(failures, item.tab.close)
            _attempt(failures, partial(item.recording.after_close, keep=failed))
            if item.shared_as is None:
                _attempt(failures, item.session.close)
            elif failed:
                _attempt(failures, partial(self._roles.discard, item.shared_as))
        # The browser log is shared by the tabs of the test: if a visitor's credentials could
        # not be read in full, none of it is shown.
        withheld = VISITOR_LOG_WITHHELD if any(v.capture_failed for v in self._visitors) else None
        _attempt(failures, partial(self._artifacts.finish, keep=failed, withheld=withheld))
        if failures:
            raise ExceptionGroup("closing the browser tabs failed", failures)

    def _new_ui(
        self,
        session: BrowserSession,
        shared_as: StaffRole | None,
        name: str,
        *,
        may_type_password: bool | None = None,
    ) -> ActorUi:
        self._names[name] += 1
        if self._names[name] > 1:
            name = f"{name}-{self._names[name]}"
        try:
            # Recording starts before the tab opens, so its first load is in the trace.
            recording = self._artifacts.record(session, name)
            tab = session.new_tab()
            recording.page_opened(tab.page)
        except Exception:
            if shared_as is None:
                session.close()
            else:
                self._roles.discard(shared_as)
            raise
        self._open.append(_Open(session, tab, recording, shared_as))
        return ActorUi(
            tab.page,
            may_type_password=not session.recorded
            if may_type_password is None
            else may_type_password,
            keep_session=partial(session.keep, tab),
        )


def _attempt(failures: list[Exception], step: Callable[[], None]) -> None:
    try:
        step()
    except Exception as exc:
        failures.append(exc)
