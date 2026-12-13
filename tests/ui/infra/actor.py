"""An actor with a browser tab of its own."""

from __future__ import annotations

from functools import cached_property
from typing import Protocol

from tests.infra.actor import Actor
from tests.infra.api.client import Account
from tests.infra.api.models import StaffRole
from tests.ui.infra.actor_ui import ActorUi


class ActorBrowser(Protocol):
    """Where an actor's tab comes from (``scope.py``)."""

    def signed_in(self, account: Account, shared_as: StaffRole | None) -> ActorUi: ...

    def signed_out(self) -> ActorUi: ...


class UiActor(Actor):
    """``ui`` is the app in a browser tab of this user's own. Two actors can have their tabs
    open at the same time."""

    def __init__(self, account: Account, browser: ActorBrowser, shared_as: StaffRole | None):
        super().__init__(account)
        self._browser = browser
        self._shared_as = shared_as

    @cached_property
    def ui(self) -> ActorUi:
        """The test's tab for this actor. The first use of any actor's ``ui`` in a worker
        starts the browser; a test that never asks for one starts nothing."""
        return self._browser.signed_in(self._account, self._shared_as)
