"""The real class-level fixtures of tests/conftest.py, in a throwaway project. Only the
stack's edges are faked: the simulator, the databases and the admin API. Each writes what it
is asked to a journal file, which works across xdist workers."""

from __future__ import annotations

from collections import Counter

import pytest

from tests.infra.settings import REQUIRED
from tests.infra_tests.conftest import Project

_JOURNAL = """
from pathlib import Path

JOURNAL = Path(__file__).with_name("journal.txt")

def journal(line):
    with JOURNAL.open("a") as stream:
        stream.write(line + "\\n")

def read():
    return JOURNAL.read_text().split("\\n")[:-1] if JOURNAL.exists() else []
"""

_FAKE_STACK = """
import os
import pytest
from tests.conftest import (
    codec, drone_factory_for, framework_log, namespace_factory, namespaces, redactor, settings,
    suite_drones, suite_namespace, waiter, worker_tag,
)
from tests.client.response import ApiResponse
from tests.client.models import Drone
from tests.infra.skyhaul import Databases

from stack_journal import journal, read

class Simulator:
    def reset(self, namespace):
        journal(f"reset {namespace}")

class Postgres:
    def live_drone_ids(self, namespace):
        lines = [line.split() for line in read()]
        removed = {line[1] for line in lines if line[0] == "removed"}
        return tuple(
            line[1] for line in lines
            if line[0] == "registered" and line[1].startswith(namespace + "-")
            and line[1] not in removed
        )

class Drones:
    def register(self, drone_id, name, home):
        journal(f"registered {drone_id}")
        drone = Drone(id=drone_id, name=name, home=home, state=None)
        return ApiResponse(201, {}, _data=drone)

    def remove(self, drone_id):
        if os.environ.get("FAIL_REMOVAL"):
            raise RuntimeError(f"the API refused to remove {drone_id}")
        journal(f"removed {drone_id}")
        return ApiResponse(204, {})

class Api:
    drones = Drones()
    alerts = None

@pytest.fixture(scope="session")
def simulator():
    return Simulator()

@pytest.fixture(scope="session")
def skyhaul_db():
    return Databases(postgres=Postgres(), redis=None)

@pytest.fixture(scope="session")
def skyhaul_api():
    return Api()
"""

_SUITE = """
import pytest
from stack_journal import journal

class TestSuite:
    @pytest.fixture(scope="class")
    @classmethod
    def courier(cls, suite_drones):
        journal("setup")
        yield suite_drones.register()
        journal("teardown")

    def test_one(self, courier):
        journal(f"saw {courier.id}")

    def test_fails(self, courier):
        journal(f"saw {courier.id}")
        raise AssertionError("the suite assertion")

    def test_two(self, courier):
        journal(f"saw {courier.id}")

    def test_three(self, courier):
        journal(f"saw {courier.id}")
"""


@pytest.fixture
def suite(project: Project, monkeypatch: pytest.MonkeyPatch) -> Project:
    values = {name: "http://unused.test" for name in REQUIRED}
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("FAIL_REMOVAL", raising=False)
    project.write("stack_journal.py", _JOURNAL)
    project.write("tests/e2e/api/conftest.py", _FAKE_STACK)
    project.write("tests/e2e/api/test_suite.py", _SUITE)
    return project


def _journal(project: Project) -> list[list[str]]:
    written = (project.root / "journal.txt").read_text()
    return [line.split() for line in written.splitlines()]


def _assert_one_namespace_set_up_once_and_emptied(lines: list[list[str]]) -> None:
    done = Counter(line[0] for line in lines)
    assert (done["setup"], done["teardown"], done["registered"], done["removed"]) == (1, 1, 1, 1)
    (drone,) = {line[1] for line in lines if line[0] in ("registered", "removed", "saw")}
    resets = [line[1] for line in lines if line[0] == "reset"]
    assert resets == [drone.partition("-")[0]] * 2  # before the setup and at cleanup
    # The drone goes after the last test used it.
    kinds = [line[0] for line in lines]
    assert kinds.index("removed") > max(i for i, kind in enumerate(kinds) if kind == "saw")


@pytest.mark.parametrize(
    "options",
    [[], ["-n", "4", "--dist", "loadgroup"]],
    ids=["one-process", "four-workers"],
)
@pytest.mark.parametrize("retries", [[], ["--skyhaul-retries"]], ids=["once", "with-retries"])
def test_a_suite_is_set_up_once_and_cleaned_up_when_a_test_in_it_fails(
    suite: Project, options: list[str], retries: list[str]
) -> None:
    result = suite.run(*options, *retries, "--skyhaul-results=results.json")

    result.assert_outcomes(passed=3, failed=1)
    result.stdout.fnmatch_lines(["*the suite assertion*"])
    lines = _journal(suite)
    _assert_one_namespace_set_up_once_and_emptied(lines)
    assert sum(line[0] == "saw" for line in lines) == (6 if retries else 4)
    # Grouped for xdist, yet reported under the ids that quarantine.yaml uses.
    assert "@" not in (suite.root / "results.json").read_text()


def test_a_suite_whose_last_test_fails_is_cleaned_up_after_its_retries(suite: Project) -> None:
    suite.write("tests/e2e/api/test_suite.py", _SUITE.split("    def test_two")[0])

    suite.run("--skyhaul-retries").assert_outcomes(passed=1, failed=1)

    _assert_one_namespace_set_up_once_and_emptied(_journal(suite))


def test_a_cleanup_error_is_reported_beside_the_assertion_not_instead_of_it(
    suite: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAIL_REMOVAL", "1")

    result = suite.run()

    result.assert_outcomes(passed=3, failed=1, errors=1)
    result.stdout.fnmatch_lines(["*the suite assertion*"])
    result.stdout.fnmatch_lines(["*cleanup of namespace e*failed*"])
    result.stdout.fnmatch_lines(["*the API refused to remove*"])
    # The other cleanup steps still ran.
    assert [line[0] for line in _journal(suite)].count("reset") == 2


def test_a_suite_whose_setup_fails_halfway_is_still_cleaned_up(suite: Project) -> None:
    broken = _SUITE.replace(
        "        yield suite_drones.register()\n",
        "        suite_drones.register()\n"
        "        raise RuntimeError('setup broke')\n"
        "        yield\n",
    )
    suite.write("tests/e2e/api/test_suite.py", broken)

    suite.run().assert_outcomes(errors=4)

    done = Counter(line[0] for line in _journal(suite))
    assert done["registered"] == done["removed"] == 1


def test_a_quarantine_id_still_matches_a_grouped_suite_test(suite: Project) -> None:
    suite.quarantine(
        "entries:\n"
        "  - test: tests/e2e/api/test_suite.py::TestSuite::test_fails\n"
        "    state: flaky\n    date: 2026-12-01\n    reason: Sometimes.\n"
        "    links: ['https://github.com/example/skyhaul/issues/7']\n"
    )

    suite.run("-n", "2", "--dist", "loadgroup").assert_outcomes(passed=3, skipped=1)


_USER_SUITE = """
import os
import pytest
from stack_journal import journal

class TestUsers:
    @pytest.fixture(scope="class")
    @classmethod
    def clerk(cls, suite_actors):
        journal("setup")
        return "clerk"

    def test_one(self, clerk): journal(f"worker {os.environ['PYTEST_XDIST_WORKER']}")
    def test_two(self, clerk): journal(f"worker {os.environ['PYTEST_XDIST_WORKER']}")
    def test_three(self, clerk): journal(f"worker {os.environ['PYTEST_XDIST_WORKER']}")
    def test_four(self, clerk): journal(f"worker {os.environ['PYTEST_XDIST_WORKER']}")
"""

_FAKE_USERS = """
@pytest.fixture(scope="class")
def suite_actors():
    return None
"""


def test_a_suite_with_its_own_users_stays_on_one_worker(suite: Project) -> None:
    suite.write("tests/e2e/api/conftest.py", _FAKE_STACK + _FAKE_USERS)
    suite.write("tests/e2e/api/test_suite.py", _USER_SUITE)

    suite.run("-n", "4", "--dist", "loadgroup").assert_outcomes(passed=4)

    lines = _journal(suite)
    assert [line[0] for line in lines].count("setup") == 1
    assert len({line[1] for line in lines if line[0] == "worker"}) == 1
