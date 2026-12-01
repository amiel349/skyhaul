"""The safety rules of the quarantine bot's workflow, read from the file, so that a later edit
cannot quietly drop one. It is the one E2E workflow that can write."""

from __future__ import annotations

import re
from typing import Any

import yaml

from tests.infra_tests.conftest import REPOSITORY
from tools.quarantine_bot import evidence

WORKFLOWS = REPOSITORY / ".github/workflows"
WORKFLOW = WORKFLOWS / "e2e-quarantine.yml"


def _workflow() -> dict[Any, Any]:
    loaded: dict[Any, Any] = yaml.safe_load(WORKFLOW.read_text())
    return loaded


def _job() -> dict[str, Any]:
    (job,) = _workflow()["jobs"].values()
    found: dict[str, Any] = job
    return found


def test_it_starts_on_mondays_or_by_hand_and_a_manual_run_is_dry_unless_unticked() -> None:
    # YAML reads the key "on" as True.
    triggers = _workflow()[True]
    (schedule,) = triggers["schedule"]
    dry_run = triggers["workflow_dispatch"]["inputs"]["dry_run"]

    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert schedule["cron"].split()[2:] == ["*", "*", "1"]
    assert (dry_run["type"], dry_run["default"]) == ("boolean", True)
    (decide,) = [s for s in _job()["steps"] if "env" in s]
    assert decide["env"]["DRY_RUN"] == "${{ inputs.dry_run && '1' || '' }}"
    assert decide["run"].endswith("python -m tools.quarantine_bot ${DRY_RUN:+--dry-run}")


def test_only_the_one_job_can_write_and_only_what_it_needs_on_the_default_branch() -> None:
    assert _workflow()["permissions"] == {"contents": "read"}
    assert _job()["permissions"] == {
        "contents": "write",
        "pull-requests": "write",
        "issues": "write",
        "actions": "read",
    }
    assert _job()["if"] == (
        "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)"
    )
    assert _job()["timeout-minutes"] <= 30


def test_one_step_gets_the_workflow_token_and_there_is_no_other_secret() -> None:
    text = WORKFLOW.read_text()
    with_token = [s for s in _job()["steps"] if "github.token" in str(s)]

    assert [s["env"]["GH_TOKEN"] for s in with_token] == ["${{ github.token }}"]
    assert "tools.quarantine_bot" in with_token[0]["run"]
    assert text.count("github.token") == 1
    assert not re.search(r"secrets\.|GITHUB_TOKEN|pull_request_target", text)
    assert "env" not in _job()


def test_it_runs_the_default_branch_with_its_history_and_keeps_no_credential_or_cache() -> None:
    checkout, uv, *rest = _job()["steps"]

    assert checkout["with"] == {
        "ref": "${{ github.event.repository.default_branch }}",
        "fetch-depth": 0,
        "persist-credentials": False,
    }
    # setup-uv caches by default on GitHub's runners, and takes the workflow's token.
    assert uv["with"] == {"enable-cache": False, "github-token": ""}
    assert not [s for s in rest if "uses" in s]


def test_actions_are_pinned_to_the_commits_the_other_workflows_use() -> None:
    pinned = r"uses: ([\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+)\n"
    own = re.findall(pinned, WORKFLOW.read_text())
    elsewhere = set(re.findall(pinned, (WORKFLOWS / "e2e.yml").read_text()))

    assert len(own) == WORKFLOW.read_text().count("uses:") == 2
    assert set(own) <= elsewhere


def test_no_expression_is_pasted_into_a_script() -> None:
    assert not [s for s in _job()["steps"] if "${{" in s.get("run", "")]


def test_one_bot_runs_at_a_time_and_is_not_cancelled_halfway() -> None:
    assert _workflow()["concurrency"] == {
        "group": "e2e-quarantine-bot",
        "cancel-in-progress": False,
    }


def test_the_bot_reads_exactly_the_results_that_the_e2e_workflow_uploads() -> None:
    text = (WORKFLOWS / evidence.WORKFLOW).read_text()
    uploaded = [
        name.replace("${{ github.run_attempt }}", "2")
        for name in re.findall(r"name: (.*-results-attempt-\$\{\{ github\.run_attempt \}\})", text)
    ]
    main, flaky = uploaded
    prefix = "${{ env.PREFIX }}"

    assert evidence.RESULTS_ARTIFACT.fullmatch(main.replace(prefix, "e2e-main"))
    assert evidence.RESULTS_ARTIFACT.fullmatch(flaky)
    assert not evidence.RESULTS_ARTIFACT.fullmatch(main.replace(prefix, "e2e-canary"))
