"""Every text the bot writes. Besides its own words, a text holds only accepted test ids,
dates, counts, run ids and issue links: nothing else from an artifact, no error text and no
mention of anyone. Test ids stand in code spans in Markdown. No text uses a word that closes
an issue when merged: a skipped test's issue stays open."""

from __future__ import annotations

import datetime
from collections.abc import Collection, Mapping
from typing import Final

from tools.quarantine_bot.github import Issue
from tools.quarantine_bot.rules import Decision, Move

BRANCH_PREFIX: Final = "bot/e2e-quarantine-"
MAX_RUN_LINKS: Final = 5


def run_links(repository: str, runs: Collection[int]) -> tuple[str, ...]:
    """Links to the newest of ``runs``, which come newest first."""
    newest = list(runs)[:MAX_RUN_LINKS]
    return tuple(f"https://github.com/{repository}/actions/runs/{run}" for run in newest)


def entry_reason(runs: int, today: datetime.date, days: int) -> str:
    return (
        f"Passed only after a rerun in {runs} runs of E2E main in the {days} days to "
        f"{today.isoformat()} (quarantine bot)."
    )


def issue_title(test: str) -> str:
    return f"Skipped E2E test: {test}"


def issue_marker(test: str) -> str:
    """How a later run finds the issue of a test, even if a person renamed it."""
    return f"<!-- quarantine-bot test={test} -->"


def is_issue_of(issue: Issue, test: str) -> bool:
    return issue.title == issue_title(test) or issue_marker(test) in (issue.body or "")


def issue_body(repository: str, move: Move, today: datetime.date, days: int) -> str:
    links = "".join(f"- {link}\n" for link in run_links(repository, move.runs))
    return (
        f"{issue_marker(move.test)}\n"
        f"The quarantined test `{move.test}` failed in {len(move.runs)} runs of E2E flaky "
        f"in the {days} days to {today.isoformat()}.\n\n{links}\n"
        "The quarantine bot proposes to skip it, in a pull request that a person merges. "
        "A skipped test does not run at all. Only a person takes it out of quarantine, "
        "after investigating.\n"
    )


def pull_request_title(decision: Decision) -> str:
    count = len(decision.additions) + len(decision.moves)
    return f"test: update the E2E quarantine ({count} test(s))"


def commit_message(decision: Decision) -> str:
    lines = [f"add as flaky: {a.test} ({len(a.runs)} runs)" for a in decision.additions]
    lines += [f"flaky to skip: {m.test} ({len(m.runs)} runs)" for m in decision.moves]
    return pull_request_title(decision) + "\n\n" + "\n".join(lines) + "\n"


def pull_request_body(
    repository: str,
    decision: Decision,
    issues: Mapping[str, str],
    closed_issues: Collection[str],
    today: datetime.date,
    days: int,
) -> str:
    """``issues`` gives the issue of every moved test; ``closed_issues`` names the tests
    whose reused issue is closed."""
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
        parts.append(
            f"- `{added.test}`: passed only after a rerun in {len(added.runs)} runs.{failed}\n"
            + _nested(run_links(repository, added.runs))
        )
    if decision.moves:
        parts.append("\n## Move from flaky to skip\n\nThese stop running.\n\n")
    for move in decision.moves:
        state = " (closed: reopen it if work remains)" if move.test in closed_issues else ""
        parts.append(
            f"- `{move.test}`: failed in {len(move.runs)} runs of the flaky job. "
            f"Issue: {issues[move.test]}{state}\n" + _nested(run_links(repository, move.runs))
        )
    parts.append(
        "\n## Before merging\n\n"
        "- **CI has not run.** A pull request opened with a workflow's own token starts no "
        "workflow. **Close this pull request and reopen it** to start the checks.\n"
        "- Only a person merges it. While it is open, the bot proposes nothing new.\n"
        "- The bot only adds entries or moves them from flaky to skip. Only a person removes "
        "or relaxes one. After such a change, results from before it never count again.\n"
    )
    return "".join(parts)


def _nested(links: Collection[str]) -> str:
    return "".join(f"  - {link}\n" for link in links)
