"""The tools the E2E workflow calls: which changes run which job, whether anything is
quarantined as flaky, the Allure tool, and printing logs that may hold a secret."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from coverage import CoverageData

from tests.infra_tests.conftest import REPOSITORY, Project
from tools import allure_report, safe_output
from tools.e2e_stack import Stack


def _canary(kind: str) -> str:
    return "".join(["Canary", kind, "Lm58cDq2"])


# --- which jobs a change needs -------------------------------------------------------------


def _jobs(*paths: str) -> set[str]:
    done = subprocess.run(  # noqa: S603 - the repository's own script
        ["bash", str(REPOSITORY / "scripts/ci-changes.sh")],  # noqa: S607
        input="".join(f"{path}\n" for path in paths),
        capture_output=True,
        text=True,
        check=True,
    )
    return {line.partition("=")[0] for line in done.stdout.split() if line.endswith("=true")}


@pytest.mark.parametrize(
    "path",
    [
        "services/api/src/skyhaul_api/logs.py",
        "web/src/App.vue",
        "contracts/schemas/ack.json",
        "deploy/compose.e2e.yaml",
        "tests/e2e/ui/test_alerts.py",
        "tools/e2e_stack.py",
        "scripts/gen-env.sh",
        ".env.example",
        ".dockerignore",
        "uv.lock",
        "pyproject.toml",
        "Makefile",
        ".github/workflows/e2e.yml",
        "scripts/ci-integration-result.sh",
    ],
)
def test_a_change_to_what_the_stack_or_the_suite_depends_on_runs_e2e(path: str) -> None:
    assert "e2e" in _jobs(path)


@pytest.mark.parametrize(
    "path",
    [
        "tests/infra/waiting.py",
        "tools/upload_gate.py",
        "uv.lock",
        "pyproject.toml",
        "deploy/web/nginx.conf",
        ".claude/skills/e2e-tests/SKILL.md",
    ],
)
def test_a_change_the_framework_tests_read_runs_the_python_job(path: str) -> None:
    assert "python" in _jobs(path)


def test_redis_acl_changes_run_integration() -> None:
    assert "integration" in _jobs("deploy/redis/start.sh")


def test_every_change_that_runs_integration_runs_the_python_job() -> None:
    """The merged coverage floors need the coverage of both."""
    script = (REPOSITORY / "scripts/ci-changes.sh").read_text()
    rules = [line for line in script.splitlines() if "integration=true" in line]

    assert rules
    assert all("python=true" in rule for rule in rules)


def test_a_documentation_change_runs_neither(tmp_path: Path) -> None:
    assert _jobs("README.md", "docs/adr/0021-e2e-framework.md") == set()


# --- the required integration check ---------------------------------------------------------

REQUIRED_CHECK = "Integration · Testcontainers RabbitMQ, Postgres, Redis"
"""The name that branch protection waits for: without it no pull request can be merged."""


def _integration_result(changes: str, needed: str, parts: str) -> int:
    done = subprocess.run(  # noqa: S603 - the repository's own script
        ["bash", str(REPOSITORY / "scripts/ci-integration-result.sh")],  # noqa: S607
        env={"CHANGES": changes, "NEEDED": needed, "PARTS": parts, "PATH": os.environ["PATH"]},
        capture_output=True,
        check=False,
    )
    return done.returncode


@pytest.mark.parametrize(
    "results", [("success", "true", "success"), ("success", "false", "skipped")]
)
def test_the_integration_check_passes_when_every_part_did_or_none_was_needed(
    results: tuple[str, str, str],
) -> None:
    assert _integration_result(*results) == 0


@pytest.mark.parametrize(
    "results",
    [
        ("success", "true", "failure"),
        ("success", "true", "cancelled"),
        ("success", "true", "skipped"),
        ("failure", "", "skipped"),
        ("cancelled", "", "skipped"),
        ("success", "", "skipped"),
    ],
)
def test_the_integration_check_fails_on_anything_else(results: tuple[str, str, str]) -> None:
    assert _integration_result(*results) != 0


def test_the_required_check_always_runs_and_stands_for_the_parts() -> None:
    workflow = yaml.safe_load((REPOSITORY / ".github/workflows/ci.yml").read_text())
    (check,) = [job for job in workflow["jobs"].values() if job["name"] == REQUIRED_CHECK]

    assert check["if"] == "always()"
    assert set(check["needs"]) == {"changes", "python", "integration-parts"}


def test_the_integration_jobs_judge_the_real_results() -> None:
    """What the script is fed, and that no job hides a failure from it."""
    jobs = yaml.safe_load((REPOSITORY / ".github/workflows/ci.yml").read_text())["jobs"]
    check, parts = jobs["integration"], jobs["integration-parts"]
    result = check["steps"][1]  # right after the checkout: nothing can fail or skip before it
    (tests,) = [step for step in parts["steps"] if "pytest" in step.get("run", "")]

    assert "if" not in result
    assert result["run"] == "scripts/ci-integration-result.sh"
    assert result["env"] == {
        "CHANGES": "${{ needs.changes.result }}",
        "NEEDED": "${{ needs.changes.outputs.integration }}",
        "PARTS": "${{ needs.integration-parts.result }}",
    }
    assert "pytest -m integration " in tests["run"]
    assert tests["run"].endswith("${{ matrix.select }}")
    for holder in (check, parts, *check["steps"], *parts["steps"]):
        assert "continue-on-error" not in holder


def test_the_integration_parts_leave_no_folder_out() -> None:
    """What one part ignores, another one selects."""
    workflow = yaml.safe_load((REPOSITORY / ".github/workflows/ci.yml").read_text())
    parts = workflow["jobs"]["integration-parts"]["strategy"]["matrix"]["include"]
    words = [word for part in parts for word in part["select"].split()]
    ignored = {w.removeprefix("--ignore=") for w in words if w.startswith("--ignore=")}

    assert ignored == {w for w in words if not w.startswith("--")}
    assert sum("--ignore=" in part["select"] for part in parts) == 1


def test_the_merged_coverage_names_every_job_whose_data_is_missing(tmp_path: Path) -> None:
    workflow = yaml.safe_load((REPOSITORY / ".github/workflows/ci.yml").read_text())
    parts = workflow["jobs"]["integration-parts"]["strategy"]["matrix"]["include"]

    done = subprocess.run(  # noqa: S603 - the repository's own script
        ["bash", str(REPOSITORY / "scripts/ci-merged-coverage.sh"), str(tmp_path)],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )

    missing = {
        line.partition(": ")[2] for line in done.stdout.splitlines() if "No coverage data" in line
    }
    assert done.returncode == 1
    assert missing == {"unit", *(part["part"] for part in parts)}


def test_the_merged_gate_runs_whenever_both_kinds_of_tests_passed() -> None:
    workflow = yaml.safe_load((REPOSITORY / ".github/workflows/ci.yml").read_text())
    steps = workflow["jobs"]["integration"]["steps"]
    (gate,) = [step for step in steps if "ci-merged-coverage.sh" in step.get("run", "")]
    (skipped,) = [step for step in steps if "No merged floors" in step.get("name", "")]
    needed = "needs.changes.outputs.integration == 'true' && needs.python.result"

    assert gate["if"] == f"{needed} == 'success'"
    assert skipped["if"] == f"{needed} != 'success'"
    assert gate["run"].splitlines()[-1] == ('scripts/ci-merged-coverage.sh "$RUNNER_TEMP/coverage"')


PARTS = ("unit", "api", "drone_sim", "the rest")


def _merged_gate(root: Path, lines: dict[str, list[int]], broken: str = "") -> int:
    """The real scripts on a package of 10 statements, with the ``lines`` each part covered.
    Its floors: 20% for the unit tests, 80% merged."""
    package = root / "services/a/src/pkg_a/one.py"
    package.parent.mkdir(parents=True)
    package.write_text("".join(f"x{number} = {number}\n" for number in range(10)))
    scripts = root / "scripts"
    scripts.mkdir()
    for name in ("ci-merged-coverage.sh", "check_coverage.py"):
        shutil.copy(REPOSITORY / "scripts" / name, scripts)
    (scripts / "coverage_floors.toml").write_text("[floors]\npkg_a = 20\n[merged]\npkg_a = 80\n")
    for part in PARTS:
        file = root / f"data/coverage-{part}/.coverage"
        file.parent.mkdir(parents=True)
        data = CoverageData(basename=str(file))
        data.add_lines({str(package): lines[part]})
        data.write()
        data.close()
        if part == broken:
            file.write_bytes(file.read_bytes()[:100])
    uv = root / "bin/uv"  # `uv run X` is X of this environment: the project here has no lock
    uv.parent.mkdir()
    uv.write_text('#!/bin/sh\nshift\nexec "$@"\n')
    uv.chmod(0o755)
    path = os.pathsep.join([str(uv.parent), str(Path(sys.executable).parent), os.environ["PATH"]])
    return subprocess.run(
        ["bash", "scripts/ci-merged-coverage.sh", "data"],  # noqa: S607
        cwd=root,
        env={"PATH": path},
        capture_output=True,
        check=False,
    ).returncode


ENOUGH = {"unit": [1, 2, 3], "api": [4, 5, 6], "drone_sim": [7, 8], "the rest": [9]}


def test_the_merged_gate_adds_up_what_each_part_covered(tmp_path: Path) -> None:
    assert _merged_gate(tmp_path, ENOUGH) == 0


def test_the_merged_gate_fails_below_the_merged_floor_even_above_the_unit_floor(
    tmp_path: Path,
) -> None:
    assert _merged_gate(tmp_path, {**ENOUGH, "api": []}) == 1


def test_the_merged_gate_fails_on_data_it_cannot_read(tmp_path: Path) -> None:
    everything = {part: list(range(1, 11)) for part in PARTS}

    assert _merged_gate(tmp_path, everything, broken="drone_sim") != 0


# --- is anything quarantined as flaky ------------------------------------------------------

PLAIN = "def test_plain():\n    pass\n"
MARKED = """
import pytest

@pytest.mark.skyhaul_flaky(reason="sometimes")
def test_marked():
    pass
"""
MARKED_AND_SKIPPED = """
import pytest

@pytest.mark.skyhaul_flaky(reason="sometimes")
@pytest.mark.skyhaul_skip(reason="broken", issue="https://github.com/o/r/issues/1")
def test_marked():
    pass
"""
ENTRY = """
entries:
  - test: tests/e2e/api/test_sample.py::test_plain
    state: flaky
    date: 2026-12-01
    reason: Fails now and then.
    links: ["https://github.com/o/r/issues/1"]
"""


def _ask(project: Project) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "tools.flaky_quarantine", "tests/e2e/api"],
        cwd=project.root,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("source", "quarantine", "answer"),
    [
        (PLAIN, "entries: []", "any=false"),
        (PLAIN, ENTRY, "any=true"),
        (MARKED, "entries: []", "any=true"),
        (MARKED_AND_SKIPPED, "entries: []", "any=false"),
    ],
    ids=["none", "in-the-file", "marked-on-the-test", "skip-wins"],
)
def test_the_flaky_job_is_told_whether_anything_is_quarantined_as_flaky(
    project: Project, source: str, quarantine: str, answer: str
) -> None:
    project.write("tests/e2e/api/test_sample.py", source)
    project.quarantine(quarantine)

    done = _ask(project)

    assert (done.returncode, done.stdout.strip()) == (0, answer)


def test_a_suite_that_cannot_be_collected_is_an_error_not_an_empty_quarantine(
    project: Project,
) -> None:
    project.write("tests/e2e/api/test_sample.py", "import no_such_module\n")

    done = _ask(project)

    assert (done.returncode, done.stdout) == (1, "")


# --- the canary ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("options", "outcomes"),
    [([], {"passed": 1, "deselected": 1}), (["--skyhaul-canary"], {"passed": 1, "failed": 1})],
    ids=["a-normal-run", "asked-for"],
)
def test_the_canary_runs_only_when_asked_for(
    project: Project, options: list[str], outcomes: dict[str, int]
) -> None:
    project.write("tests/e2e/api/test_sample.py", PLAIN)
    project.write("tests/canary/test_canary.py", "def test_fails():\n    assert False\n")

    # Even a run aimed at the whole of tests/.
    project.run(*options).assert_outcomes(**outcomes)


def test_make_adds_the_canary_only_with_canary_1() -> None:
    def recipe(*variables: str) -> str:
        command = ["make", "-n", "e2e", *variables]
        done = subprocess.run(  # noqa: S603 - make, with words of this test
            command, cwd=REPOSITORY, capture_output=True, text=True, check=True
        )
        return done.stdout

    assert "canary" not in recipe()
    assert "canary" not in recipe("CANARY=")
    assert "tests/canary --skyhaul-canary" in recipe("CANARY=1")


# --- the Allure tool -------------------------------------------------------------------------


def test_a_download_without_the_pinned_checksum_is_refused_and_not_unpacked(
    tmp_path: Path,
) -> None:
    with pytest.raises(allure_report.ReportError, match="checksum"):
        allure_report.install(tmp_path / "cli", fetch=lambda url: b"another release")

    assert not (tmp_path / "cli").exists()


def test_the_report_gets_the_earlier_history_and_a_reference_of_no_results(
    tmp_path: Path,
) -> None:
    results, history = tmp_path / "results", tmp_path / "history"
    results.mkdir()
    history.mkdir()
    (results / "a-result.json").write_text("{}")
    (history / "history.json").write_text("{}")
    (history / "linked.json").symlink_to(results / "a-result.json")
    inputs: dict[str, list[str]] = {}

    def generate(cli: Path, source: Path, out: Path) -> None:
        inputs[out.name] = sorted(str(p.relative_to(source)) for p in source.rglob("*"))

    allure_report.report(
        tmp_path, results, tmp_path / "out", history, tmp_path / "reference", generate
    )

    assert inputs == {
        "out": ["a-result.json", "history", "history/history.json"],
        "reference": [],
    }
    assert [p.name for p in results.iterdir()] == ["a-result.json"]


# --- logs that may hold a secret -------------------------------------------------------------


class LogsOfAStack:
    def __init__(self, logs: str, secret: str) -> None:
        self._logs = logs
        self._secret = secret

    def secret_values(self) -> tuple[str, ...]:
        return (self._secret,)

    def all_logs(self, lines: int) -> str:
        return self._logs


def test_startup_logs_are_printed_redacted_or_not_at_all(
    capsys: pytest.CaptureFixture[str],
) -> None:
    secret = _canary("Startup")
    printable = LogsOfAStack(f"api-1  | cannot reach redis with {secret}", secret)
    # A credential field the redactor has no rule for, on a line behind compose's prefix.
    hidden = LogsOfAStack('api-1  | {"csrf": 1, "name": "cookie", "value": "abc123xyz"}', secret)

    for stack in (printable, hidden):
        safe_output.main(["stack-logs"], stack=stack)  # type: ignore[arg-type]

    output = "".join(capsys.readouterr())
    assert "cannot reach redis" in output
    assert "Output withheld" in output
    assert secret not in output
    assert "abc123xyz" not in output


def test_the_stacks_secrets_are_its_generated_values_and_its_logs_are_the_two_services(
    tmp_path: Path,
) -> None:
    (tmp_path / ".env.e2e").write_text(
        "POSTGRES_USER=skyhaul\nDB_API_PASSWORD=one\nJWT_SECRET=two\nSIM_CONTROL_TOKEN=three\n"
        "ANTHROPIC_API_KEY=\nE2E_ADMIN_EMAIL=a@example.com\n"
    )
    commands: list[list[str]] = []

    def docker(command: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        assert options["capture_output"] is True
        assert options["timeout"] == 7
        return subprocess.CompletedProcess(command, 0, stdout="api\n", stderr="ingestor\n")

    stack = Stack(root=tmp_path, runner=docker, env={})

    assert stack.secret_values() == ("one", "two", "three")
    assert stack.service_logs("2026-12-01T10:00:00+00:00", 7) == "api\n\ningestor\n"
    (command,) = commands
    assert command[:4] == ["docker", "compose", "-p", "skyhaul-e2e"]
    assert command[-2:] == ["api", "ingestor"]


@pytest.mark.parametrize("path", ["scripts/seed.py", "scripts/test_seed.py"])
def test_a_change_to_a_script_that_pytest_collects_runs_the_python_job(path: str) -> None:
    assert {"python", "compose"} <= _jobs(path)
