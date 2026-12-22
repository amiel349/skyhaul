"""The browser fixtures of the UI suites, and their ``skyhaul``: tests/e2e/ui/conftest.py and
tests/canary/conftest.py import them. Nothing outside those suites starts a browser."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import expect

from tests.client.client import ApiSessions, SkyhaulApi
from tests.client.edge import EdgeProbes
from tests.client.framework_log import FrameworkLog
from tests.client.redaction import Redactor
from tests.e2e.ui.infra.browser import BrowserHost, playwright_with_temp_files_in
from tests.e2e.ui.infra.browser_artifacts import BrowserArtifacts
from tests.e2e.ui.infra.browser_log import BrowserLog
from tests.e2e.ui.infra.facade import UiSkyhaul
from tests.e2e.ui.infra.scope import BrowserScope
from tests.e2e.ui.infra.sessions import RoleSessions, SessionFactory
from tests.e2e.ui.infra.visitor import UiVisitors
from tests.infra import plugins
from tests.infra.actors import Actors
from tests.infra.artifacts.outcome import has_failed
from tests.infra.copilot import ScriptedChat
from tests.infra.events.hub import Events
from tests.infra.missions import MissionWaits
from tests.infra.settings import Settings
from tests.infra.skyhaul import Databases
from tests.infra.waiting import Waiter
from tests.infra.workspace import StaffWorkspace


@pytest.fixture(scope="session")
def browser_host(
    settings: Settings, browser_type_launch_args: dict[str, Any], artifacts_workspace: Path
) -> Iterator[BrowserHost]:
    """Starts nothing until a test asks an actor for its ``ui``. The launch options are
    pytest-playwright's, so ``--headed`` and ``--slowmo`` work."""
    # Once for the whole session: the default of every `expect` in the tests.
    expect.set_options(timeout=settings.timeouts.ui_expect * 1000)
    temp_files = artifacts_workspace / "tmp"
    host = BrowserHost(browser_type_launch_args, playwright_with_temp_files_in(temp_files))
    yield host
    host.close()


@pytest.fixture(scope="session")
def artifacts_workspace(pytestconfig: pytest.Config, worker_id: str) -> Iterator[Path]:
    """The worker's private folder for recordings that have not been scrubbed or checked.
    Nothing in it is published. It is deleted with the worker's session, and the run's
    directory around it by the controller, whatever happened to the worker."""
    folder = pytestconfig.stash[plugins.ARTIFACTS].recordings.folder_for(worker_id)
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture(scope="session")
def session_factory(
    browser_host: BrowserHost, settings: Settings, redactor: Redactor, artifacts_workspace: Path
) -> SessionFactory:
    return SessionFactory(
        browser_host.browser, settings.web_url, settings.timeouts, redactor, artifacts_workspace
    )


@pytest.fixture(scope="session")
def role_sessions(session_factory: SessionFactory) -> Iterator[RoleSessions]:
    sessions = RoleSessions(session_factory)
    yield sessions
    sessions.close()


@pytest.fixture
def browser_artifacts(
    request: pytest.FixtureRequest,
    redactor: Redactor,
    framework_log: FrameworkLog,
    artifacts_workspace: Path,
) -> BrowserArtifacts:
    artifacts = plugins.item_artifacts(request.node, artifacts_workspace)
    browser_log = BrowserLog(redactor, framework_log)
    return BrowserArtifacts(request.node.nodeid, artifacts, browser_log, artifacts_workspace)


@pytest.fixture
def browser_scope(
    role_sessions: RoleSessions,
    session_factory: SessionFactory,
    browser_artifacts: BrowserArtifacts,
    request: pytest.FixtureRequest,
    # Not used here. Asking for them sets them up first, so they are torn down after the
    # tabs: a page never watches its own drones or user being removed, or going silent.
    actors: Actors,
    staff_workspace: StaffWorkspace,
) -> Iterator[BrowserScope]:
    scope = BrowserScope(role_sessions, session_factory, browser_artifacts)
    yield scope
    scope.close(failed=has_failed(request.node))


@pytest.fixture
def skyhaul(  # the root conftest's, with a browser
    actors: Actors,
    browser_scope: BrowserScope,
    skyhaul_db: Databases,
    staff_workspace: StaffWorkspace,
    live_events: Events,
    waiter: Waiter,
    api_sessions: ApiSessions,
    skyhaul_api: SkyhaulApi,
    edge_probes: EdgeProbes,
    scripted_chat: ScriptedChat,
    settings: Settings,
) -> Iterator[UiSkyhaul]:
    facade = UiSkyhaul(
        actors=actors,
        browser=browser_scope,
        db=skyhaul_db,
        workspace=staff_workspace,
        visitors=UiVisitors(
            browser_scope, api_sessions, waiter, timeout=settings.timeouts.slow_operation
        ),
        events=live_events,
        waiter=waiter,
        sessions=api_sessions.session_probe(),
        edge=edge_probes,
        scripted_chat=scripted_chat,
        missions=MissionWaits(
            skyhaul_api.missions, waiter, timeout=settings.timeouts.slow_operation
        ),
    )
    yield facade
    # Before the browser scope closes the visitors' contexts, and after a failure too.
    facade.close()
