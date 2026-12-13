"""Everything the bot writes to GitHub: issues, one new branch with one commit, and a pull
request. It never pushes to main, merges, forces or deletes.

The order keeps a failure recoverable. The new file is first built with a stand-in for any
missing issue and checked, so that a bad change writes nothing at all. Then:

1. Issues. First everything is read: the state of the issue an entry links to already, and
   the bot's earlier issues. A failed read therefore writes nothing. An issue is opened only
   for a test that has none, open or closed: an earlier one of the bot is used again, also
   that of a run that failed before its pull request.
2. A new branch, named after this workflow run, so that it never meets an older one.
3. The commit, checked by the invariant right before it is made.
4. The pull request.

GitHub's answer to step 4 may be lost after it opened the pull request. So after any failure
but the refusal by the repository setting, the pull request is looked up by its branch and
base: found is success, not found is "not opened", and if that fails too, the outcome is
unknown and said to be.

Without a pull request, the branch and the issues stay. A person can open it from the branch
(it then counts as the bot's open pull request); otherwise the next run reuses the issues and
makes a branch of its own. An unused branch blocks nothing, and a person may delete it.

This module and what it imports run in the job that can write: no pytest, and no test code
but the reader of the quarantine file.
"""

from __future__ import annotations

import datetime
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from tests.infra.policy.quarantine import QuarantineError, load_quarantine
from tools.quarantine_bot import invariant, messages
from tools.quarantine_bot.decision import MAX_CHANGES, Decision, Move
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
        """The new file, checked. ``issues`` gives the link of every addition and of every move
        that needs one."""
        name = self.repository.full_name
        additions = [
            NewEntry(
                test=a.test,
                date=self.today.isoformat(),
                reason=messages.entry_reason(a.run_count, self.today, self.window_days),
                links=(issues[a.test], *messages.run_links(name, a.runs)),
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
        needing = [m.test for m in self.decision.moves if not m.issue]
        return dict.fromkeys([*(a.test for a in self.decision.additions), *needing], stand_in)


def open_bot_pull_request(github: GitHub, repository: Repository) -> PullRequest | None:
    """The open pull request that makes the bot wait: from a branch of this repository named
    exactly as the bot names them, into the default branch. A fork's branch of the same name
    does not count. Its author is not asked: after a failed run, a person opens the pull
    request from the bot's branch by hand, and that one must count too."""
    return next(
        (
            pr
            for pr in github.open_pull_requests()
            if _is_from(pr, repository)
            and messages.BRANCH_NAME.fullmatch(pr.head.ref)
            and pr.base.ref == repository.default_branch
        ),
        None,
    )


def _is_from(pr: PullRequest, repository: Repository) -> bool:
    return pr.head.repo is not None and pr.head.repo.id == repository.id


@dataclass(frozen=True)
class Delivered:
    pull_request: PullRequest | None
    """None if the file does not change."""
    failing_issues: tuple[str, ...]


def deliver(github: GitHub, proposal: Proposal, branch: str) -> Delivered:
    if not messages.BRANCH_NAME.fullmatch(branch):
        raise BotError("the bot writes to branches of its own only")
    main = proposal.repository.default_branch
    old = github.read_file(QUARANTINE_PATH, ref=proposal.base_sha)
    proposal.new_content(old.text, proposal.stand_in_issues())
    if github.branch_tip(main) != proposal.base_sha:
        raise BotError(f"{main} moved while the bot was reading: start a new run")

    issues, closed_issues = _issues(github, proposal)
    new = proposal.new_content(old.text, issues)
    failing = tuple(issues[f.test] for f in proposal.decision.failing if f.test in issues)
    if not (proposal.decision.additions or proposal.decision.moves):
        return Delivered(None, failing)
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
    body = messages.pull_request_body(
        proposal.repository.full_name,
        proposal.decision,
        issues,
        closed_issues,
        proposal.today,
        proposal.window_days,
    )
    try:
        opened = github.create_pull_request(
            title=messages.pull_request_title(proposal.decision),
            head=branch,
            base=main,
            body=body,
        )
    except PullRequestsNotAllowed as error:
        why = f"The repository setting {ALLOW_SETTING} is off (Settings, Actions, General)."
        raise _not_opened(error, why, branch) from None
    except GitHubError as error:
        opened = _opened_after_all(github, proposal.repository, branch, error)
    return Delivered(opened, failing)


def _opened_after_all(
    github: GitHub, repository: Repository, branch: str, error: GitHubError
) -> PullRequest:
    """The pull request of ``branch``, if GitHub opened it although the request failed."""
    main = repository.default_branch
    owner = repository.full_name.partition("/")[0]
    try:
        found = github.pull_requests_for(head=f"{owner}:{branch}", base=main)
    except GitHubError as lookup:
        raise BotError(
            f"{error}. {lookup}. THE OUTCOME IS UNKNOWN: the pull request may be open. Look "
            f"for one from the branch {branch} into {main}; if there is none, open it from "
            "the branch by hand or start a new run. Any issue stays."
        ) from None
    for pr in found:
        if _is_from(pr, repository) and (pr.head.ref, pr.base.ref) == (branch, main):
            return pr
    # GitHub's wording of the refusal may change: the likeliest cause is named too.
    why = f"Check that the repository setting {ALLOW_SETTING} is on."
    raise _not_opened(error, why, branch)


def _not_opened(error: GitHubError, why: str, branch: str) -> BotError:
    return BotError(
        f"{error}. NO PULL REQUEST WAS OPENED. {why} The branch {branch} and any issue "
        "stay. Open the pull request from the branch by hand, or fix the cause and start "
        "a new run: it reuses the issues and makes a new branch."
    )


def existing_issue(
    issues: list[Issue], test: str, today: datetime.date, window_days: int
) -> Issue | None:
    """The bot's issue that a new finding about ``test`` would use. One closed before the
    window says nothing about the runs in it."""
    since = today - datetime.timedelta(days=window_days)
    return _preferred([i for i in issues if messages.is_issue_of(i, test)], since)


def _issues(github: GitHub, proposal: Proposal) -> tuple[dict[str, str], set[str]]:
    """The issue of every test of the decision, and the tests whose issue is closed. Everything
    is read before the first issue is opened."""
    name = proposal.repository.full_name
    decision = proposal.decision
    links: dict[str, str] = {}
    closed: set[str] = set()
    needing: list[_Wanted] = [
        _Wanted(a.test, messages.flaky_finding(a.test, a.run_count), a.runs, recent=True)
        for a in decision.additions
    ]
    needing += [
        _Wanted(
            f.test, messages.failing_finding(f.test, f.run_count), f.runs, recent=True, capped=True
        )
        for f in decision.failing
    ]
    for move in decision.moves:
        if own := _own_issue(move, name):
            link, number = own
            links[move.test] = link
            if github.issue(number).state == "closed":
                closed.add(move.test)
        elif move.issue:  # an issue elsewhere: not the bot's to read
            links[move.test] = move.issue
        else:
            finding = messages.skip_finding(move.test, move.run_count)
            needing.append(_Wanted(move.test, finding, move.runs))
    existing = github.bot_issues() if needing else []
    left = MAX_CHANGES
    for wanted in needing:
        if wanted.recent:
            found = existing_issue(existing, wanted.test, proposal.today, proposal.window_days)
        else:
            found = _preferred([i for i in existing if messages.is_issue_of(i, wanted.test)])
        if found is None:
            # Counted here, after the look-up: tests that have an issue take no place.
            if wanted.capped and not left:
                continue
            left -= wanted.capped
            body = messages.issue_body(
                name,
                wanted.test,
                wanted.finding,
                wanted.runs,
                proposal.today,
                proposal.window_days,
            )
            found = github.create_issue(messages.issue_title(wanted.test), body)
        elif found.state == "closed":
            closed.add(wanted.test)
        links[wanted.test] = found.html_url
    return links, closed


@dataclass(frozen=True)
class _Wanted:
    test: str
    finding: tuple[str, str]
    runs: tuple[int, ...]
    recent: bool = False
    """A closed issue is used again only if it was closed within the window."""
    capped: bool = False
    """A failing test: at most MAX_CHANGES issues are opened for them in one run."""


def _own_issue(move: Move, repository: str) -> tuple[str, int] | None:
    """The first of the entry's links that is an issue of this repository, and its number."""
    pattern = re.compile(rf"https://github\.com/{re.escape(repository)}/issues/([0-9]+)")
    matches = (pattern.fullmatch(link) for link in move.links)
    return next(((m[0], int(m[1])) for m in matches if m), None)


def _preferred(issues: list[Issue], closed_after: datetime.date | None = None) -> Issue | None:
    """An open one before a closed one, then the newest."""
    usable = [
        i
        for i in issues
        if closed_after is None or i.closed_at is None or i.closed_at.date() >= closed_after
    ]
    return max(usable, key=lambda i: (i.state == "open", i.number), default=None)
