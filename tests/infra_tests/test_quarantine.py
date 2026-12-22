from __future__ import annotations

from pathlib import Path

import pytest

from tests.infra.policy.quarantine import QuarantineError, load_quarantine
from tests.infra_tests.conftest import REPOSITORY, Project

ISSUE = "https://github.com/example/skyhaul/issues/7"

TESTS = """
import pytest

def test_flaky():
    pass

def test_broken():
    raise AssertionError("must not run")

def test_healthy():
    pass

class TestGroup:
    @pytest.mark.parametrize("case", ["a", "b"])
    def test_cases(self, case):
        pass
"""
FILE = "tests/e2e/api/test_sample.py"


def _entry(test: str, state: str, *, link: str = ISSUE, extra: str = "") -> str:
    return (
        f"  - test: {test}\n    state: {state}\n    date: 2026-12-01\n"
        f"    reason: Fails sometimes.\n    links: ['{link}']\n{extra}"
    )


def _entries(*entries: str) -> str:
    return "entries:\n" + "".join(entries)


@pytest.fixture
def sample(project: Project) -> Project:
    project.write(FILE, TESTS)
    return project


def test_the_committed_quarantine_file_is_valid() -> None:
    load_quarantine(REPOSITORY / "tests" / "quarantine.yaml", REPOSITORY)


@pytest.mark.parametrize(
    ("document", "problem"),
    [
        ("[]", "invalid"),
        ("entries: [", "cannot read"),
        (_entries(_entry(f"{FILE}::test_flaky", "broken")), "state"),
        (_entries(_entry(f"{FILE}::test_flaky", "flaky", extra="    until: soon\n")), "until"),
        (_entries(_entry(f"{FILE}::test_flaky", "flaky", link="issue 7")), "https URL"),
        (_entries(_entry(f"{FILE}::test_broken", "skip", link="https://example.com")), "issue"),
        (
            _entries(_entry(f"{FILE}::test_flaky", "flaky")).replace("Fails sometimes.", "' '"),
            "reason",
        ),
        (_entries(_entry(f"{FILE}::test_flaky", "flaky")).replace("2026-12-01", "later"), "date"),
        (_entries(*[_entry(f"{FILE}::test_flaky", "flaky")] * 2), "listed twice"),
        (_entries(_entry(f"{FILE}::test_gone", "flaky")), "unknown test"),
        (_entries(_entry(f"{FILE}::TestGroup::test_flaky", "flaky")), "unknown test"),
        (_entries(_entry("tests/e2e/api/test_gone.py::test_flaky", "flaky")), "unknown test"),
        (_entries(_entry(FILE, "flaky")), "unknown test"),
    ],
)
def test_an_invalid_or_stale_file_is_refused(tmp_path: Path, document: str, problem: str) -> None:
    (tmp_path / FILE).parent.mkdir(parents=True)
    (tmp_path / FILE).write_text(TESTS)
    (tmp_path / "quarantine.yaml").write_text(document)

    with pytest.raises(QuarantineError, match=problem):
        load_quarantine(tmp_path / "quarantine.yaml", tmp_path)


@pytest.mark.parametrize("workers", [[], ["-n", "2"]], ids=["one-process", "xdist"])
def test_a_stale_id_fails_the_run_with_its_name(sample: Project, workers: list[str]) -> None:
    sample.quarantine(_entries(_entry(f"{FILE}::test_gone", "flaky")))

    result = sample.run(*workers)

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines([f"*unknown test: {FILE}::test_gone*"])


def test_a_stale_parametrized_case_fails_collection(sample: Project) -> None:
    sample.quarantine(_entries(_entry(f"{FILE}::TestGroup::test_cases[z]", "flaky")))

    result = sample.run()

    assert result.ret != pytest.ExitCode.OK
    assert "unknown test case(s)" in result.stdout.str() + result.stderr.str()


@pytest.mark.parametrize("workers", [[], ["-n", "2"]], ids=["one-process", "xdist"])
def test_the_main_run_leaves_out_quarantined_tests_and_says_why(
    sample: Project, workers: list[str]
) -> None:
    content = _entries(
        _entry(f"{FILE}::test_flaky", "flaky"),
        _entry(f"{FILE}::test_broken", "skip"),
        _entry(f"{FILE}::TestGroup::test_cases[a]", "flaky"),
    )
    quarantine = sample.quarantine(content)

    result = sample.run(*workers)

    result.assert_outcomes(passed=2, skipped=3)
    result.stdout.fnmatch_lines([f"*quarantined (skip): Fails sometimes.*{ISSUE}*"])
    result.stdout.fnmatch_lines(["*quarantined (flaky): *make e2e-flaky*"])
    assert quarantine.read_text() == content  # no run ever changes the file


@pytest.mark.parametrize("workers", [[], ["-n", "2"]], ids=["one-process", "xdist"])
def test_the_flaky_set_runs_only_the_flaky_tests(sample: Project, workers: list[str]) -> None:
    sample.quarantine(
        _entries(
            _entry(f"{FILE}::test_flaky", "flaky"),
            _entry(f"{FILE}::test_broken", "skip"),
            _entry(f"{FILE}::TestGroup::test_cases", "flaky"),
        )
    )

    result = sample.run(*workers, "--skyhaul-set=flaky")

    result.assert_outcomes(passed=3)


def test_an_empty_flaky_set_is_a_good_run(sample: Project) -> None:
    assert sample.run("--skyhaul-set=flaky").ret == pytest.ExitCode.OK


@pytest.mark.parametrize(
    "marker",
    [
        "skyhaul_skip",
        "skyhaul_skip(reason='broken')",
        f"skyhaul_skip(issue='{ISSUE}')",
        "skyhaul_skip(reason='broken', issue='#7')",
    ],
)
def test_a_skip_marker_without_reason_and_issue_link_fails_collection(
    project: Project, marker: str
) -> None:
    project.write(FILE, f"import pytest\n\n@pytest.mark.{marker}\ndef test_x():\n    pass\n")

    result = project.run()

    assert result.ret != pytest.ExitCode.OK
    assert "needs reason=... and issue=" in result.stdout.str() + result.stderr.str()


def test_markers_written_on_a_test_apply_too(project: Project) -> None:
    project.write(
        FILE,
        "import pytest\n\n"
        f"@pytest.mark.skyhaul_skip(reason='broken', issue='{ISSUE}')\n"
        "def test_x():\n    raise AssertionError\n\n"
        "@pytest.mark.skyhaul_flaky(reason='timing')\n"
        "def test_y():\n    pass\n",
    )

    project.run().assert_outcomes(skipped=2)
    project.run("--skyhaul-set=flaky").assert_outcomes(passed=1, deselected=1)


def test_the_all_set_runs_quarantined_tests_too(project: Project) -> None:
    project.write(
        FILE,
        "import pytest\n\n"
        "@pytest.mark.skyhaul_flaky(reason='now and then')\ndef test_flaky():\n    pass\n\n"
        f"@pytest.mark.skyhaul_skip(reason='broken', issue='{ISSUE}')\n"
        "def test_skipped():\n    pass\n",
    )

    project.run("--skyhaul-set=all").assert_outcomes(passed=2)


def test_a_misspelled_marker_is_an_error(project: Project) -> None:
    project.write(FILE, "import pytest\n\n@pytest.mark.skyhaul_flakey\ndef test_x():\n    pass\n")

    assert project.run().ret != pytest.ExitCode.OK
