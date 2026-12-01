"""The safety rules of the E2E workflow, read from the file, so that a later edit cannot
quietly drop one. The repository and its job logs are public."""

from __future__ import annotations

import re
from typing import Any

import pytest
import yaml

from tests.infra_tests.conftest import REPOSITORY

WORKFLOW = REPOSITORY / ".github/workflows/e2e.yml"
GATED = "always() && steps.gate.outcome == 'success'"


def _workflow() -> dict[Any, Any]:
    loaded: dict[Any, Any] = yaml.safe_load(WORKFLOW.read_text())
    return loaded


def _steps(job: str) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = _workflow()["jobs"][job]["steps"]
    return steps


def _using(job: str, action: str) -> list[dict[str, Any]]:
    return [s for s in _steps(job) if s.get("uses", "").startswith(f"{action}@")]


def test_it_can_only_read_and_never_sees_a_secret_or_a_pull_request_with_one() -> None:
    document = _workflow()
    text = WORKFLOW.read_text()

    assert document["permissions"] == {"contents": "read"}
    assert not any("permissions" in job for job in document["jobs"].values())
    assert "pull_request_target" not in text
    assert not re.search(r"secrets\.|GITHUB_TOKEN|github\.token", text)


def test_actions_are_pinned_by_commit_and_checkouts_keep_no_credentials() -> None:
    uses = re.findall(r"uses: (.+)", WORKFLOW.read_text())

    assert uses
    assert all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+", use) for use in uses)
    checkouts = [s for job in _workflow()["jobs"] for s in _using(job, "actions/checkout")]
    assert all(s["with"]["persist-credentials"] is False for s in checkouts)


def test_no_expression_is_pasted_into_a_script() -> None:
    scripts = [s["run"] for job in _workflow()["jobs"] for s in _steps(job) if "run" in s]

    assert not [script for script in scripts if "${{" in script]


@pytest.mark.parametrize("job", ["main", "flaky"])
def test_everything_uploaded_or_cached_comes_from_behind_a_gate_that_succeeded(job: str) -> None:
    steps = _steps(job)
    names = [s.get("id") for s in steps]
    uploads = _using(job, "actions/upload-artifact")
    (history,) = [s for s in steps if s.get("id") == "history"]
    (save,) = _using(job, "actions/cache/save")

    assert len(uploads) == 3
    assert all(s["if"] == GATED for s in uploads)
    assert all(s["with"]["path"].startswith("e2e-results/upload/") for s in uploads)
    assert all(names.index("gate") < steps.index(s) for s in [*uploads, history, save])
    # The cache gets a copy of what the gate staged, and only on a run of main.
    assert history["if"].startswith(GATED)
    assert "github.ref == 'refs/heads/main'" in history["if"]
    assert "cp -R e2e-results/upload/history e2e-results/history-cache" in history["run"]
    assert save["if"] == "always() && steps.history.outputs.found == 'true'"
    assert not _using(job, "actions/cache")  # the combined action saves on its own


def test_names_are_per_run_attempt_and_kept_as_long_as_agreed() -> None:
    def uploads(job: str) -> list[tuple[str, int]]:
        found = _using(job, "actions/upload-artifact")
        return [(s["with"]["name"], s["with"]["retention-days"]) for s in found]

    attempt = "attempt-${{ github.run_attempt }}"
    assert uploads("main") == [
        (f"${{{{ env.PREFIX }}}}-results-{attempt}", 14),
        (f"${{{{ env.PREFIX }}}}-report-{attempt}", 14),
        (f"${{{{ env.PREFIX }}}}-failures-{attempt}", 7),
    ]
    assert uploads("flaky") == [
        (f"e2e-flaky-results-{attempt}", 30),
        (f"e2e-flaky-report-{attempt}", 30),
        (f"e2e-flaky-failures-{attempt}", 30),
    ]


def test_the_flaky_job_never_runs_for_a_pull_request_and_starts_nothing_without_a_flaky_test() -> (
    None
):
    flaky = _workflow()["jobs"]["flaky"]
    steps = flaky["steps"]
    asked = next(i for i, s in enumerate(steps) if s.get("id") == "quarantine")

    assert flaky["if"] == "github.event_name != 'pull_request'"
    for step in steps[asked + 1 :]:
        condition = step.get("if", "")
        # Each waits for the answer, or for a step that did.
        assert re.search(
            r"quarantine\.outputs\.any == 'true'|steps\.(stack|tests)\.outcome|"
            r"steps\.gate\.outcome == 'success'|steps\.history\.outputs",
            condition,
        ), step


@pytest.mark.parametrize("job", ["main", "flaky"])
def test_a_job_has_a_timeout_and_stops_its_stack_whatever_happened(job: str) -> None:
    (stop,) = [s for s in _steps(job) if s.get("run") == "make e2e-down"]

    assert stop["if"].startswith("always()")
    assert _workflow()["jobs"][job]["timeout-minutes"] <= 30


def test_the_canary_is_off_unless_a_person_switches_it_on() -> None:
    document = _workflow()
    # YAML reads the key "on" as True.
    canary = document[True]["workflow_dispatch"]["inputs"]["canary"]

    assert (canary["type"], canary["default"]) == ("boolean", False)
    assert document["jobs"]["main"]["env"]["CANARY"] == "${{ inputs.canary && '1' || '' }}"


@pytest.mark.parametrize("name", ["ci.yml", "e2e.yml"])
def test_gitleaks_is_checked_against_a_digest_pinned_in_the_repository(name: str) -> None:
    text = (REPOSITORY / ".github/workflows" / name).read_text()

    assert re.search(r"GITLEAKS_SHA256: [0-9a-f]{64}\n", text)
    assert "checksums.txt" not in text
    downloads = text.count('curl -sSfLO "$base/$file"')
    assert downloads == text.count('echo "$GITLEAKS_SHA256  $file" | sha256sum -c -') > 0


@pytest.mark.parametrize("name", ["ci.yml", "e2e.yml"])
def test_a_failed_diff_fails_the_step_that_decides_which_jobs_run(name: str) -> None:
    document = yaml.safe_load((REPOSITORY / ".github/workflows" / name).read_text())
    (step,) = [s for s in document["jobs"]["changes"]["steps"] if s.get("id") == "f"]

    assert step["run"].startswith("set -o pipefail\n")
