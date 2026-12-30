"""Retries and flaky reporting, proven on real pytest runs."""

from __future__ import annotations

import pytest

from tests.infra.policy.results import Outcome, ResultEntry, RunResults
from tests.infra.utils.json_files import read_json
from tests.infra_tests.conftest import Project

# A file marks the first attempt, so the second one passes in any worker.
FIRST_TIME = """
from pathlib import Path

def first_time(name):
    marker = Path(__file__).with_name(name)
    if marker.exists():
        return False
    marker.touch()
    return True

"""
TESTS = (
    FIRST_TIME
    + """
def test_fails_once():
    assert not first_time("call"), "only the first time"

def test_always_fails():
    raise AssertionError("every time")

def test_passes():
    pass
"""
)
SETUP_AND_TEARDOWN = (
    FIRST_TIME
    + """
import pytest

@pytest.fixture
def setup_fails_once():
    assert not first_time("setup"), "setup"

@pytest.fixture
def teardown_fails_once():
    yield
    assert not first_time("teardown"), "teardown"

def test_setup(setup_fails_once):
    pass

def test_teardown(teardown_fails_once):
    pass
"""
)
XDIST = pytest.mark.parametrize("workers", [[], ["-n", "2"]], ids=["one-process", "xdist"])


def _results(project: Project) -> dict[str, ResultEntry]:
    document = read_json(project.root / "out" / "results.json", RunResults)
    return {result.test.rpartition("::")[2]: result for result in document.tests}


@XDIST
def test_a_pass_after_a_rerun_is_reported_as_flaky(project: Project, workers: list[str]) -> None:
    project.write("tests/e2e/api/test_sample.py", TESTS)

    result = project.run(*workers, "--skyhaul-retries", "--skyhaul-results=out/results.json")

    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(
        ["*flaky: passed only after a rerun*", "FLAKY *::test_fails_once (2 attempts)"]
    )
    found = {name: (r.outcome, r.attempts) for name, r in _results(project).items()}
    assert found == {
        "test_fails_once": (Outcome.FLAKY, 2),
        "test_always_fails": (Outcome.FAILED, 3),
        "test_passes": (Outcome.PASSED, 1),
    }
    assert "only the first time" in str(_results(project)["test_fails_once"].first_error)
    document = read_json(project.root / "out" / "results.json", RunResults)
    assert document.flaky == ["tests/e2e/api/test_sample.py::test_fails_once"]
    assert document.summary == {"passed": 1, "failed": 1, "skipped": 0, "flaky": 1}
    assert (document.retries_enabled, document.exit_status) == (True, 1)


@pytest.mark.parametrize("stop", ["pytest.exit('done', 0)", "raise KeyboardInterrupt"])
def test_a_test_in_which_the_run_was_stopped_did_not_pass(project: Project, stop: str) -> None:
    source = f"import pytest\n\ndef test_stops():\n    {stop}\n"
    project.write("tests/e2e/api/test_sample.py", source)

    project.run("--skyhaul-results=out/results.json")

    stopped = _results(project)["test_stops"]
    assert stopped.outcome is Outcome.FAILED
    assert stopped.first_error == "the run stopped before the test ended"


@XDIST
def test_a_flaky_fixture_makes_the_test_flaky(project: Project, workers: list[str]) -> None:
    project.write("tests/e2e/api/test_fixtures.py", SETUP_AND_TEARDOWN)

    result = project.run(*workers, "--skyhaul-retries", "--skyhaul-results=out/results.json")

    assert result.ret == pytest.ExitCode.OK
    found = {name: r.outcome for name, r in _results(project).items()}
    assert found == {"test_setup": Outcome.FLAKY, "test_teardown": Outcome.FLAKY}


SERVER_ERRORS = (
    FIRST_TIME
    + """
from tests.client.contract import ContractError
from tests.client.transport import ApiError, ServerError
import pytest

def test_contract_error_once():
    if first_time("contract"):
        raise ContractError("GET /api/v1/alerts -> 200: items.0: no raised_at")

def test_server_error_once():
    if first_time("server"):
        raise ServerError("POST", "/api/v1/sandbox", 500, "internal_error", "boom", "c-1")

@pytest.fixture
def events():
    yield
    if first_time("events"):
        raise ExceptionGroup("live events were lost", [ValueError(), ContractError("no id")])

@pytest.fixture
def actors():
    yield
    if first_time("actors"):
        raise ServerError("DELETE", "/api/v1/users/1", 500, "internal_error", "boom", "c-3")

def test_contract_error_in_a_group_once(events):
    pass

def test_two_fixtures_fail_once(actors, events):
    pass

def test_harmless_group_once():
    if first_time("harmless"):
        raise ExceptionGroup("closing failed", [ValueError()])

def test_refusal_once():
    if first_time("refusal"):
        raise ApiError("POST", "/api/v1/sandbox", 409, "sandbox_active", "busy", "c-2")
"""
)


def test_a_server_or_contract_error_fails_at_once_while_a_refusal_is_retried(
    project: Project,
) -> None:
    """A rerun hid a 500 from POST /sandbox (run 49495716496, issue #319)."""
    project.write("tests/e2e/api/test_server.py", SERVER_ERRORS)

    project.run("--skyhaul-retries", "--skyhaul-results=out/results.json")

    found = {name: (r.outcome, r.attempts) for name, r in _results(project).items()}
    assert found == {
        "test_contract_error_once": (Outcome.FAILED, 1),
        "test_server_error_once": (Outcome.FAILED, 1),
        "test_contract_error_in_a_group_once": (Outcome.FAILED, 1),
        "test_two_fixtures_fail_once": (Outcome.FAILED, 1),
        "test_harmless_group_once": (Outcome.FLAKY, 2),
        "test_refusal_once": (Outcome.FLAKY, 2),
    }


def test_retries_are_off_unless_asked_for(project: Project) -> None:
    project.write("tests/e2e/api/test_sample.py", TESTS)

    project.run("--skyhaul-results=out/results.json").assert_outcomes(passed=1, failed=2)

    assert {r.attempts for r in _results(project).values()} == {1}


def test_the_environment_variable_turns_retries_on(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    project.write("tests/e2e/api/test_sample.py", TESTS)
    monkeypatch.setenv("E2E_RETRIES", "1")

    project.run("--skyhaul-results=out/results.json")

    assert _results(project)["test_always_fails"].attempts == 3


def test_the_framework_unit_tests_are_never_retried(project: Project) -> None:
    project.write("tests/infra_tests/test_sample.py", TESTS)

    project.run("--skyhaul-retries", "--skyhaul-results=out/results.json")

    assert {r.attempts for r in _results(project).values()} == {1}


_TIMEOUT_PROBE = """
def test_timeout(request):
    marker = request.node.get_closest_marker("timeout")
    print("timeout marker:", None if marker is None else marker.args)
"""


@pytest.mark.parametrize(
    ("folder", "multiplier", "expected"),
    [("e2e/api", "", "(90.0,)"), ("e2e/api", "2", "(180.0,)"), ("infra_tests", "2", "None")],
)
def test_only_e2e_tests_get_the_e2e_timeout(
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    folder: str,
    multiplier: str,
    expected: str,
) -> None:
    project.write(f"tests/{folder}/test_probe.py", _TIMEOUT_PROBE)
    monkeypatch.setenv("E2E_TIMEOUT_MULTIPLIER", multiplier)

    result = project.run("-s")

    result.stdout.fnmatch_lines([f"*timeout marker: {expected}*"])


@XDIST
def test_a_main_run_in_which_every_test_is_skipped_does_not_pass(
    project: Project, workers: list[str]
) -> None:
    project.write(
        "tests/e2e/api/test_left_out.py",
        """
import pytest

@pytest.mark.skyhaul_flaky(reason="quarantined")
def test_flaky():
    pass

@pytest.mark.skip(reason="skipped")
def test_skipped():
    pass
""",
    )

    result = project.run(*workers, "--skyhaul-results=out/results.json")

    assert result.ret == pytest.ExitCode.NO_TESTS_COLLECTED
    document = read_json(project.root / "out" / "results.json", RunResults)
    assert document.exit_status == pytest.ExitCode.NO_TESTS_COLLECTED
