"""A throwaway pytest project that loads the framework's plugins the way tests/ does."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.client import transport
from tests.client.contract import ApiContract
from tests.client.events import listener

REPOSITORY = Path(__file__).resolve().parents[2]

_CONFTEST = """
import pytest
from tests.infra import plugins

def pytest_addoption(parser):
    plugins.add_options(parser)

@pytest.hookimpl(trylast=True)
def pytest_configure(config):
    plugins.install(config)
"""


class AnyAnswer(ApiContract):
    """A contract that accepts whatever it is shown."""

    def __init__(self) -> None:
        super().__init__({"fleet-api.v1.json": {"servers": [{"url": "/"}], "paths": {}}})

    def check_response(self, *_: object) -> None:
        pass

    def check_event(self, *_: object) -> None:
        pass


@pytest.fixture(autouse=True)
def fakes_answer_what_they_like(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake servers and sockets here answer the few fields a test is about. A test of the
    contract check itself passes its contract (``contract=``)."""
    for module in (transport, listener):
        monkeypatch.setattr(module, "api_contract", AnyAnswer)


class Project:
    def __init__(self, pytester: pytest.Pytester) -> None:
        self.pytester = pytester
        self.root = pytester.path
        pytester.makeini("[pytest]\naddopts = --strict-markers\n")
        pytester.makeconftest(_CONFTEST)
        self.quarantine("entries: []")

    def write(self, path: str, content: str) -> Path:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        return target

    def quarantine(self, content: str) -> Path:
        return self.write("tests/quarantine.yaml", content)

    def run(self, *args: str) -> pytest.RunResult:
        return self.pytester.runpytest_subprocess("tests", "-rs", *args)


@pytest.fixture
def project(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.setenv("PYTHONPATH", str(REPOSITORY))
    # Whatever the outer run sets must not change what these runs prove.
    outer = ("E2E_RETRIES", "E2E_TIMEOUT_MULTIPLIER", "E2E_SERVICE_LOGS", "PYTEST_ADDOPTS")
    for name in outer:
        monkeypatch.delenv(name, raising=False)
    return Project(pytester)
