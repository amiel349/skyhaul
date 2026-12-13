"""The safety rules of the quarantine bot's workflow, read from the file, so that a later edit
cannot quietly drop one. It is the one E2E workflow that can write."""

from __future__ import annotations

import re
import tomllib
from typing import Any

import yaml

from tests.infra_tests.conftest import REPOSITORY
from tools.quarantine_bot import evidence

WORKFLOWS = REPOSITORY / ".github/workflows"
WORKFLOW = WORKFLOWS / "e2e-quarantine.yml"


def _workflow() -> dict[Any, Any]:
    loaded: dict[Any, Any] = yaml.safe_load(WORKFLOW.read_text())
    return loaded


def _job(name: str) -> dict[str, Any]:
    found: dict[str, Any] = _workflow()["jobs"][name]
    return found


def _steps() -> list[dict[str, Any]]:
    return [step for job in _workflow()["jobs"].values() for step in job["steps"]]


def _runs(name: str) -> list[str]:
    return [step["run"] for step in _job(name)["steps"] if "run" in step]


ON_THE_DEFAULT_BRANCH = (
    "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)"
)


def test_it_starts_on_mondays_or_by_hand_and_a_manual_run_is_dry_unless_unticked() -> None:
    # YAML reads the key "on" as True.
    triggers = _workflow()[True]
    (schedule,) = triggers["schedule"]
    dry_run = triggers["workflow_dispatch"]["inputs"]["dry_run"]

    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert schedule["cron"].split()[2:] == ["*", "*", "1"]
    assert (dry_run["type"], dry_run["default"]) == ("boolean", True)
    (decide,) = [s for s in _job("decide")["steps"] if "env" in s]
    assert decide["env"]["DRY_RUN"] == "${{ inputs.dry_run && '1' || '' }}"
    assert decide["run"].endswith("python -m tools.quarantine_bot ${DRY_RUN:+--dry-run}")


def test_the_job_that_installs_the_tests_and_decides_can_only_read() -> None:
    assert list(_workflow()["jobs"]) == ["decide", "propose"]
    assert _workflow()["permissions"] == {"contents": "read"}
    assert _job("decide")["permissions"] == {
        "contents": "read",
        "actions": "read",
        "issues": "read",
        "pull-requests": "read",
    }
    assert _job("decide")["if"] == ON_THE_DEFAULT_BRANCH
    assert _runs("decide")[0] == "uv sync --locked --group e2e"


def test_a_dry_run_or_an_empty_decision_never_starts_the_job_that_can_write() -> None:
    propose = _job("propose")

    assert propose["needs"] == "decide"
    assert " ".join(propose["if"].split()) == (
        f"{ON_THE_DEFAULT_BRANCH} && !inputs.dry_run && needs.decide.outputs.decision != ''"
    )
    assert propose["permissions"] == {
        "contents": "write",
        "pull-requests": "write",
        "issues": "write",
    }


def test_the_job_that_can_write_installs_only_the_writers_locked_group_and_runs_only_it() -> None:
    assert _runs("propose") == [
        "uv sync --locked --only-group quarantine-writer",
        "uv run --no-sync python -m tools.quarantine_bot.propose",
    ]
    project = tomllib.loads((REPOSITORY / "pyproject.toml").read_text())
    names = [re.split(r"[<>=]", d)[0] for d in project["dependency-groups"]["quarantine-writer"]]
    assert names == ["httpx", "pydantic", "pyyaml"]


def test_the_decision_passes_as_data_and_never_chooses_what_the_writer_runs() -> None:
    text = WORKFLOW.read_text()
    checkout = _job("propose")["steps"][0]
    (propose,) = [s for s in _job("propose")["steps"] if "env" in s]

    assert _job("decide")["outputs"] == {"decision": "${{ steps.decide.outputs.decision }}"}
    assert [s.get("id") for s in _job("decide")["steps"] if "env" in s] == ["decide"]
    assert propose["env"]["DECISION"] == "${{ needs.decide.outputs.decision }}"
    assert checkout["with"] == {
        "ref": "${{ github.event.repository.default_branch }}",
        "persist-credentials": False,
    }
    # The output goes to the `if` and to that environment variable, nowhere else.
    assert text.count("needs.decide.outputs") == 2
    assert "artifact@" not in text


def test_each_job_gives_the_token_to_its_bot_step_only_and_there_is_no_other_secret() -> None:
    text = WORKFLOW.read_text()
    for name in ("decide", "propose"):
        (with_token,) = [s for s in _job(name)["steps"] if "github.token" in str(s)]
        assert with_token["env"]["GH_TOKEN"] == "${{ github.token }}"  # noqa: S105 - an expression
        assert "tools.quarantine_bot" in with_token["run"]
        assert "env" not in _job(name)

    assert text.count("github.token") == 2
    assert not re.search(r"secrets\.|GITHUB_TOKEN|pull_request_target", text)


def test_no_job_keeps_a_git_credential_or_restores_a_cache() -> None:
    for name in ("decide", "propose"):
        checkout, uv, *rest = _job(name)["steps"]
        assert checkout["with"]["persist-credentials"] is False
        # setup-uv caches by default on GitHub's runners, and takes the workflow's token.
        assert uv["with"] == {"enable-cache": False, "github-token": ""}
        assert not [s for s in rest if "uses" in s]
        assert _job(name)["timeout-minutes"] <= 30
    # The decision needs the history of the quarantine file.
    assert _job("decide")["steps"][0]["with"] == {
        "ref": "${{ github.event.repository.default_branch }}",
        "fetch-depth": 0,
        "persist-credentials": False,
    }


def test_actions_are_pinned_to_the_commits_the_other_workflows_use() -> None:
    pinned = r"uses: ([\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+)\n"
    own = re.findall(pinned, WORKFLOW.read_text())
    elsewhere = set(re.findall(pinned, (WORKFLOWS / "e2e.yml").read_text()))

    assert len(own) == WORKFLOW.read_text().count("uses:") == 4
    assert set(own) <= elsewhere


def test_no_expression_is_pasted_into_a_script() -> None:
    assert not [s for s in _steps() if "${{" in s.get("run", "")]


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
