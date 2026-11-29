"""Live-stack fixtures. Root pytest discovery keeps these opt-in."""

import itertools
import os
import secrets
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
import pytest
from playwright.sync_api import BrowserContext, Error, sync_playwright

from tests.clients.fleet import Credentials, FleetClient, require_status
from tests.clients.simulator import SimulatorClient
from tests.fixtures.drones import Flight, hovering_flight
from tests.flows.dispatcher import DispatcherTab, open_dispatcher_fleet
from tests.pages.fleet import FleetPage


@pytest.fixture(scope="session")
def worker_prefix() -> str:
    # Worker restarts and simultaneous local runs each get a new prefix.
    return "e" + secrets.token_hex(6)


@pytest.fixture(scope="session")
def attempt_numbers() -> Iterator[int]:
    return itertools.count(1)


@pytest.fixture
def namespace(worker_prefix: str, attempt_numbers: Iterator[int]) -> str:
    number = next(attempt_numbers)
    if number > 0xFFF:
        raise RuntimeError("Worker exhausted its 4095 attempt namespaces")
    return f"{worker_prefix}{number:03x}"


@pytest.fixture(scope="session")
def api_url() -> str:
    return os.environ["SKYHAUL_E2E_API_URL"].rstrip("/")


@pytest.fixture(scope="session")
def admin(api_url: str) -> Iterator[FleetClient]:
    with httpx.Client(base_url=f"{api_url}/api/v1/", timeout=5, trust_env=False) as http:
        client = FleetClient(http)
        client.sign_in(Credentials(os.environ["DEV_ADMIN_EMAIL"], os.environ["DEV_ADMIN_PASSWORD"]))
        yield client


@pytest.fixture(scope="session")
def simulator() -> Iterator[SimulatorClient]:
    with httpx.Client(
        base_url=os.environ["SKYHAUL_E2E_SIM_URL"],
        headers={"Authorization": f"Bearer {os.environ['SIM_CONTROL_TOKEN']}"},
        timeout=5,
        trust_env=False,
    ) as http:
        yield SimulatorClient(http)


@pytest.fixture(scope="session")
def dispatcher(admin: FleetClient, worker_prefix: str) -> Iterator[Credentials]:
    credentials = Credentials(f"{worker_prefix}@example.invalid", secrets.token_urlsafe(32))
    response = admin.user.create_dispatcher(credentials)
    require_status(response, 201)
    user_id = response.json()["id"]
    try:
        yield credentials
    finally:
        require_status(admin.user.deactivate(user_id), 200)


@contextmanager
def signed_in_browser(credentials: Credentials) -> Iterator[BrowserContext]:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(timeout=15_000)
        try:
            context = browser.new_context(base_url=os.environ["SKYHAUL_E2E_WEB_URL"])
            try:
                try:
                    login = context.request.post(
                        "/api/v1/auth/login", data=credentials.body(), timeout=5_000
                    )
                except Error:
                    raise RuntimeError("Browser sign-in request failed") from None
                if login.status != 200:
                    raise RuntimeError(f"Browser sign-in returned HTTP {login.status}")
                login.dispose()
                yield context
            finally:
                context.close()
        finally:
            browser.close()


@pytest.fixture(scope="session")
def browser_session(dispatcher: Credentials) -> Iterator[BrowserContext]:
    with signed_in_browser(dispatcher) as session:
        yield session


@pytest.fixture
def dispatcher_tab(browser_session: BrowserContext) -> Iterator[DispatcherTab]:
    with open_dispatcher_fleet(browser_session) as tab:
        yield tab


@pytest.fixture
def fleet_page(dispatcher_tab: DispatcherTab) -> FleetPage:
    return dispatcher_tab.fleet


@pytest.fixture
def hovering_drone(
    namespace: str,
    admin: FleetClient,
    simulator: SimulatorClient,
    api_url: str,
    dispatcher_tab: DispatcherTab,
) -> Iterator[Flight]:
    with hovering_flight(
        namespace, admin, simulator, api_url, dispatcher_tab.access_token
    ) as flight:
        yield flight
