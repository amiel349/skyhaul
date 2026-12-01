"""Everything the bot writes to GitHub: issues, one new branch with one commit, and a pull
request. It never pushes to main, merges, forces or deletes.

The order keeps a failure recoverable. The new file is first built with a stand-in for any
missing issue and checked, so that a bad change writes nothing at all. Then:

1. Issues, only for a test that has none, open or closed: an earlier issue of the bot is used
   again, also the one of a run that failed before its pull request.
2. A new branch, named after this workflow run, so that it never meets an older one.
3. The commit, checked by the invariant right before it is made.
4. The pull request.

If step 4 is refused, the branch and the issues stay. A person can open the pull request from
the branch; otherwise the next run reuses the issues and makes a branch of its own. An unused
branch blocks nothing, and a person may delete it.
"""

from __future__ import annotations

import datetime
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from tests.infra.policy.quarantine import QuarantineError, load_quarantine
from tools.quarantine_bot import invariant, messages
from tools.quarantine_bot.editor import NewEntry, SkipMove, edit
from tools.quarantine_bot.errors import BotError
from tools.quarantine_bot.github import (
    GitHub,
    GitHubError,
    Issue,
    PullRequest,
    PullRequestsNotAllowed,
    Repository,
)
from tools.quarantine_bot.history import QUARANTINE_PATH
from tools.quarantine_bot.rules import Decision

ALLOW_SETTING = '"Allow GitHub Actions to create and approve pull requests"'


@dataclass(frozen=True)
class Proposal:
    repository: Repository
    decision: Decision
    root: Path
    """The checked-out code, which the new file is validated against."""
    base_sha: str
    today: datetime.date
    window_days: int

    def new_content(self, old: str, issues: Mapping[str, str]) -> str:
        """The new file, checked. ``issues`` gives the link of every move that needs one."""
        name = self.repository.full_name
        additions = [
            NewEntry(
                test=a.test,
                date=self.today.isoformat(),
                reason=messages.entry_reason(len(a.runs), self.today, self.window_days),
                links=messages.run_links(name, a.runs),
            )
            for a in self.decision.additions
        ]
        moves = [SkipMove(m.test, None if m.issue else issues[m.test]) for m in self.decision.moves]
        new = edit(old, additions, moves)
        self.check(old, new)
        return new

    def check(self, old: str, new: str) -> None:
        """Only an allowed change, and a file the framework loads."""
        try:
            invariant.check(old, new, repository=self.repository.full_name)
        except invariant.InvariantViolation as violation:
            raise BotError(f"refusing to change the quarantine file: {violation}") from None
        with tempfile.TemporaryDirectory() as directory:
            candidate = Path(directory) / "quarantine.yaml"
            candidate.write_text(new, encoding="utf-8")
            try:
                load_quarantine(candidate, self.root)
            except QuarantineError:
                raise BotError("the new quarantine file does not load") from None

    def stand_in_issues(self) -> dict[str, str]:
        """For the rehearsal: a link in place of each issue that is not known yet."""
        stand_in = f"https://github.com/{self.repository.full_name}/issues/0"
        return {m.test: stand_in for m in self.decision.moves if not m.issue}


def deliver(github: GitHub, proposal: Proposal, branch: str) -> PullRequest:
    if not branch.startswith(messages.BRANCH_PREFIX):
        raise BotError("the bot writes to branches of its own only")
    main = proposal.repository.default_branch
    old = github.read_file(QUARANTINE_PATH, ref=proposal.base_sha)
    proposal.new_content(old.text, proposal.stand_in_issues())
    if github.branch_tip(main) != proposal.base_sha:
        raise BotError(f"{main} moved while the bot was reading: start a new run")

    issues, closed_issues = _issues(github, proposal)
    new = proposal.new_content(old.text, issues)
    github.create_branch(branch, sha=proposal.base_sha)
    # Right before the write, on exactly what is written.
    proposal.check(old.text, new)
    github.update_file(
        QUARANTINE_PATH,
        new,
        blob_sha=old.blob_sha,
        branch=branch,
        message=messages.commit_message(proposal.decision),
    )
    links = {m.test: m.issue or issues[m.test] for m in proposal.decision.moves}
    body = messages.pull_request_body(
        proposal.repository.full_name,
        proposal.decision,
        links,
        closed_issues,
        proposal.today,
        proposal.window_days,
    )
    try:
        return github.create_pull_request(
            title=messages.pull_request_title(proposal.decision),
            head=branch,
            base=main,
            body=body,
        )
    except GitHubError as error:
        why = (
            f"The repository setting {ALLOW_SETTING} is off (Settings, Actions, General). "
            if isinstance(error, PullRequestsNotAllowed)
            # GitHub's wording may change: the likeliest cause is named either way.
            else f"Check that the repository setting {ALLOW_SETTING} is on. "
        )
        raise BotError(
            f"{error}. NO PULL REQUEST WAS OPENED. {why}The branch {branch} and any issue "
            "stay. Open the pull request from the branch by hand, or fix the cause and start "
            "a new run: it reuses the issues and makes a new branch."
        ) from None


def _issues(github: GitHub, proposal: Proposal) -> tuple[dict[str, str], set[str]]:
    """The issue of every move whose entry has none, and the tests whose issue is closed."""
    needing = [m for m in proposal.decision.moves if not m.issue]
    existing = github.bot_issues() if needing else []
    links: dict[str, str] = {}
    closed: set[str] = set()
    for move in needing:
        found = _preferred([i for i in existing if messages.is_issue_of(i, move.test)])
        if found is None:
            body = messages.issue_body(
                proposal.repository.full_name, move, proposal.today, proposal.window_days
            )
            found = github.create_issue(messages.issue_title(move.test), body)
        elif found.state == "closed":
            closed.add(move.test)
        links[move.test] = found.html_url
    return links, closed


def _preferred(issues: list[Issue]) -> Issue | None:
    """An open one before a closed one, then the newest."""
    return max(issues, key=lambda i: (i.state == "open", i.number), default=None)
