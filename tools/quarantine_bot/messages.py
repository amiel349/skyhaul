"""Every text the bot writes. Besides its own words, a text holds only accepted test ids,
dates, counts, run ids and issue links: nothing else from an artifact, no error text and no
mention of anyone. Test ids stand in code spans in Markdown. No text uses a word that closes
an issue when merged: a skipped test's issue stays open."""

from __future__ import annotations

import datetime
import re
from collections.abc import Collection, Mapping
from typing import Final

from tools.quarantine_bot.decision import Decision
from tools.quarantine_bot.github import Issue, PullRequest

BRANCH_PREFIX: Final = "bot/e2e-quarantine-"
BRANCH_NAME: Final = re.compile(re.escape(BRANCH_PREFIX) + r"[0-9]+-[0-9]+")
"""Exactly the names the bot gives its branches: the workflow run and its attempt."""
HOW_TO_START_CI: Final = 'someone with write access selects "Approve workflows to run" on it.'


def log(line: str) -> None:
    print(f"quarantine-bot: {line}", flush=True)


def branch_name(run_id: str, attempt: str) -> str:
    return f"{BRANCH_PREFIX}{run_id}-{attempt}"


def already_open(pr: PullRequest) -> str:
    """``pr`` is one whose branch name matched, so the name is safe to print."""
    return (
        f"pull request #{pr.number} from {pr.head.ref} into {pr.base.ref} is already open: "
        f"{pr.html_url}"
    )


def run_links(repository: str, runs: Collection[int]) -> tuple[str, ...]:
    return tuple(f"https://github.com/{repository}/actions/runs/{run}" for run in runs)


def entry_reason(runs: int, today: datetime.date, days: int) -> str:
    return (
        f"Passed only after a rerun in {runs} runs of E2E main in the {days} days to "
        f"{today.isoformat()} (quarantine bot)."
    )


def issue_title(test: str) -> str:
    return f"E2E test to investigate: {test}"


def issue_marker(test: str) -> str:
    """How a later run finds the issue of a test, even if a person renamed it."""
    return f"<!-- quarantine-bot test={test} -->"


def is_issue_of(issue: Issue, test: str) -> bool:
    return issue.title == issue_title(test) or issue_marker(test) in (issue.body or "")


def flaky_finding(test: str, runs: int) -> tuple[str, str]:
    return (
        f"The test `{test}` passed only after a rerun in {runs} runs of E2E main",
        "The quarantine bot proposes to move it to the flaky job, in a pull request that a "
        "person merges. Only a person takes it out of quarantine, after investigating.",
    )


def failing_finding(test: str, runs: int) -> tuple[str, str]:
    return (
        f"The test `{test}` failed every attempt in {runs} runs of E2E main",
        "This finding does not quarantine it: it stays in the main job and keeps it red. "
        "Check whether the product or the test is broken.",
    )


def skip_finding(test: str, runs: int) -> tuple[str, str]:
    return (
        f"The quarantined test `{test}` failed in {runs} runs of E2E flaky",
        "The quarantine bot proposes to skip it, in a pull request that a person merges. A "
        "skipped test does not run at all. Only a person takes it out of quarantine, after "
        "investigating.",
    )


def issue_body(
    repository: str,
    test: str,
    finding: tuple[str, str],
    runs: Collection[int],
    today: datetime.date,
    days: int,
) -> str:
    what, then = finding
    links = "".join(f"- {link}\n" for link in run_links(repository, runs))
    return (
        f"{issue_marker(test)}\n"
        f"{what} in the {days} days to {today.isoformat()}.\n\n{links}\n{then}\n"
    )


def pull_request_title(decision: Decision) -> str:
    count = len(decision.additions) + len(decision.moves)
    return f"test: update the E2E quarantine ({count} test(s))"


def commit_message(decision: Decision) -> str:
    lines = [f"add as flaky: {a.test} ({a.run_count} runs)" for a in decision.additions]
    lines += [f"flaky to skip: {m.test} ({m.run_count} runs)" for m in decision.moves]
    return pull_request_title(decision) + "\n\n" + "\n".join(lines) + "\n"


def pull_request_body(
    repository: str,
    decision: Decision,
    issues: Mapping[str, str],
    closed_issues: Collection[str],
    today: datetime.date,
    days: int,
) -> str:
    """``issues`` gives the issue of every added or moved test; ``closed_issues`` names them
    whose issue is closed."""
    parts = [
        f"The quarantine bot's proposal from the runs of main in the {days} days to "
        f"{today.isoformat()}.\n"
    ]
    if decision.additions:
        parts.append("\n## Add as flaky\n\nThese leave the main run and join the flaky job.\n\n")
    for added in decision.additions:
        failed = (
            f" It also failed every attempt in {added.failed_runs} run(s): check that it is "
            "not broken."
            if added.failed_runs
            else ""
        )
        state = " (closed: reopen it if work remains)" if added.test in closed_issues else ""
        parts.append(
            f"- `{added.test}`: passed only after a rerun in {added.run_count} runs.{failed} "
            f"Issue: {issues[added.test]}{state}\n" + _nested(run_links(repository, added.runs))
        )
    if decision.moves:
        parts.append("\n## Move from flaky to skip\n\nThese stop running.\n\n")
    for move in decision.moves:
        state = " (closed: reopen it if work remains)" if move.test in closed_issues else ""
        parts.append(
            f"- `{move.test}`: failed in {move.run_count} runs of the flaky job. "
            f"Issue: {issues[move.test]}{state}\n" + _nested(run_links(repository, move.runs))
        )
    parts.append(
        "\n## Before merging\n\n"
        "- **CI waits for approval.** The workflow runs of a pull request opened with a "
        f"workflow's own token do not start by themselves: {HOW_TO_START_CI}\n"
        "- Only a person merges it. While it is open, the bot proposes nothing new.\n"
        "- The bot only adds entries or moves them from flaky to skip. Only a person removes "
        "or relaxes one. After such a change, results from before it never count again.\n"
    )
    return "".join(parts)


def _nested(links: Collection[str]) -> str:
    return "".join(f"  - {link}\n" for link in links)
