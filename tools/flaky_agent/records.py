"""Which quarantine entry the agent works on tonight, and how it remembers.

It keeps no state of its own. Every night that worked on an entry leaves one comment on the
entry's issue, with a hidden line that says which entry and how it ended. The line names a hash
of the whole entry, so a person who changes the entry in any way gives it another try.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Final

from tests.infra.policy.quarantine import QuarantineEntry
from tools.flaky_agent.github import GitHub
from tools.flaky_agent.handed import MAY_REPEAT, Outcome
from tools.quarantine_bot.github import Issue

NIGHTS: Final = 3
"""How often an ending that says nothing final about the test may come."""
BRANCH_PREFIX: Final = "bot/flaky-agent-"
_RECORD: Final = re.compile(r"<!-- flaky-agent entry=([0-9a-f]{20}) outcome=([a-z_]+) -->\n")


def issue_title(test: str) -> str:
    return f"Flaky E2E test: {test}"


def key(entry: QuarantineEntry) -> str:
    return hashlib.sha256(entry.model_dump_json().encode()).hexdigest()[:20]


def record(entry: QuarantineEntry, outcome: Outcome) -> str:
    return f"<!-- flaky-agent entry={key(entry)} outcome={outcome} -->"


def endings(entry: QuarantineEntry, texts: Iterable[str]) -> list[Outcome]:
    """How the nights that worked on this entry ended. Only the start of a text counts: what
    follows can hold a model's words."""
    found = [match.groups() for text in texts if (match := _RECORD.match(text))]
    return [Outcome(outcome) for of, outcome in found if of == key(entry) and outcome in Outcome]


def is_done(endings: Sequence[Outcome]) -> bool:
    counted = Counter(endings)
    return any(outcome not in MAY_REPEAT or n >= NIGHTS for outcome, n in counted.items())


def issue_number(
    entry: QuarantineEntry, repository: str, bot_issues: Sequence[Issue]
) -> int | None:
    """The entry's first issue in this repository, or the one the agent opened for it."""
    own = re.compile(rf"https://github\.com/{re.escape(repository)}/issues/([0-9]+)")
    for link in entry.links:
        if match := own.fullmatch(link):
            return int(match[1])
    return next((i.number for i in bot_issues if i.title == issue_title(entry.test)), None)


def still_open(entry: QuarantineEntry, github: GitHub) -> bool:
    """Not done, and without an open pull request of the agent."""
    return pick([entry], github) is not None


def pick(entries: Sequence[QuarantineEntry], github: GitHub) -> QuarantineEntry | None:
    """The oldest entry that is not done and has no open pull request of the agent."""
    if not entries:
        return None
    repository = github.repository()
    issues = github.bot_issues()
    open_branches = [
        pr.head.ref
        for pr in github.open_pull_requests()
        if pr.head.repo is not None and pr.head.repo.id == repository.id
    ]
    for entry in sorted(entries, key=lambda e: e.date):
        if any(ref.startswith(f"{BRANCH_PREFIX}{key(entry)}-") for ref in open_branches):
            continue
        number = issue_number(entry, repository.full_name, issues)
        texts = [i.body or "" for i in issues if i.number == number]
        texts += github.bot_comments(number) if number else []
        if not is_done(endings(entry, texts)):
            return entry
    return None
