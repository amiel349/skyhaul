from collections.abc import Mapping
from pathlib import Path

import pytest

from tools.stress import StressError, Target, command, parse_runs, parse_target, stress

PY = Target("services/test_sample.py", "test_one")
ROOT = Path(__file__).resolve().parents[2]


def _junit(argv: list[str], *, tests: int, skipped: int = 0) -> None:
    path = next(a.partition("=")[2] for a in argv if a.startswith("--junitxml="))
    Path(path).write_text(
        f'<testsuites><testsuite tests="{tests}" skipped="{skipped}"/></testsuites>'
    )


def test_one_failing_run_of_many_fails_and_is_named(tmp_path: Path) -> None:
    codes = iter([0, 1, 0, 1])
    log: list[str] = []

    def run(argv: list[str], cwd: Path, env: Mapping[str, str]) -> int:
        assert env["E2E_RETRIES"] == ""
        _junit(argv, tests=1)
        return next(codes)

    assert stress(PY, 4, tmp_path, run=run, log=log.append) == 2
    assert log[-1] == "stress: FAILED 2 of 4 runs; the first was run 2"


@pytest.mark.parametrize(("tests", "skipped", "code"), [(0, 0, 0), (1, 1, 0), (0, 0, 4)])
def test_a_run_that_ran_no_test_is_never_a_pass(
    tmp_path: Path, tests: int, skipped: int, code: int
) -> None:
    def run(argv: list[str], cwd: Path, env: Mapping[str, str]) -> int:
        _junit(argv, tests=tests, skipped=skipped)
        return code

    with pytest.raises(StressError, match="no test"):
        stress(PY, 3, tmp_path, run=run, log=lambda _: None)


@pytest.mark.parametrize(
    "test", ["", "-x", "../outside.py", "tools/missing.py", "./tools/stress.py"]
)
def test_an_id_that_names_no_test_file_of_the_repository_is_refused(test: str) -> None:
    with pytest.raises(StressError):
        parse_target(test, ROOT)


@pytest.mark.parametrize("runs", ["0", "501", "5; rm", "-1"])
def test_the_number_of_runs_is_bounded(runs: str) -> None:
    with pytest.raises(StressError):
        parse_runs(runs)


@pytest.mark.parametrize(
    ("path", "browser"),
    [("web/src/components/MissionPanel.test.ts", True), ("web/src/stores/a.test.ts", False)],
)
def test_a_web_test_runs_under_the_config_of_its_project(path: str, browser: bool) -> None:
    argv, cwd = command(Target(path, "a (b)"), Path("report"), ROOT)

    assert ("vitest.browser.config.ts" in argv) is browser
    assert argv[argv.index("-t") + 1] == r"a\ \(b\)"
    assert cwd == ROOT / "web"


def test_an_e2e_test_runs_on_the_stack_even_if_quarantined() -> None:
    argv, _ = command(Target("tests/e2e/api/test_drones.py", ""), Path("report"), ROOT)

    assert "tools/e2e_stack.py" in argv
    assert "--skyhaul-set=all" in argv
    assert "--skyhaul-retries" not in argv
