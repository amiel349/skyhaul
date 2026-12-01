"""One run of the bot: read, decide, and (unless it is a dry run) propose."""

from __future__ import annotations

import datetime
import difflib
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from tests.infra.policy.quarantine import QuarantineError, load_quarantine
from tools.quarantine_bot import evidence, messages
from tools.quarantine_bot.delivery import Proposal, deliver
from tools.quarantine_bot.errors import BotError
from tools.quarantine_bot.github import GitHub, PullRequest, Repository
from tools.quarantine_bot.history import QUARANTINE_PATH, GitHistory
from tools.quarantine_bot.rules import Decision, decide

WINDOW_DAYS: Final = 7


@dataclass(frozen=True)
class QuarantineBot:
    github: GitHub
    root: Path
    """A checkout of main with its whole history."""
    known_tests: Callable[[], Collection[str]]
    """The ids pytest collects from the checkout."""
    log: Callable[[str], None]
    now: datetime.datetime

    def run(self, *, dry_run: bool, branch: str | None = None) -> None:
        """``branch`` is the new branch to propose on; a dry run needs none."""
        repository = self.github.repository()
        open_pr = self._open_bot_pull_request(repository)
        if open_pr is not None:
            already = f"the bot's pull request is already open: {open_pr.html_url}"
            if not dry_run:
                self.log(f"{already}. Nothing to do: nothing was written.")
                return
            self.log(f"{already}. A real run would do nothing. The decision follows anyway.")

        history = GitHistory(self.root)
        # A re-run of an old workflow run may check out an old commit, which lacks a person's
        # latest change of the file.
        if self.github.branch_tip(repository.default_branch) != history.head:
            raise BotError(
                f"the checkout is not the tip of {repository.default_branch}: start a new run"
            )
        try:
            entries = load_quarantine(self.root / QUARANTINE_PATH, self.root)
        except QuarantineError as error:
            raise BotError(str(error)) from None
        observations = evidence.collect(
            self.github,
            repository,
            since=self.now - datetime.timedelta(days=WINDOW_DAYS),
            on_main=history.on_main,
            log=self.log,
        )
        decision = decide(
            observations, entries, self.known_tests(), history.tested_after_last_change
        )
        self._report(decision)
        if not decision:
            return
        proposal = Proposal(
            repository, decision, self.root, history.head, self.now.date(), WINDOW_DAYS
        )
        if dry_run:
            self._preview(proposal)
            return
        if branch is None:
            raise BotError("no name for the new branch")
        if self._open_bot_pull_request(repository) is not None:
            self.log("a bot pull request was opened meanwhile. Nothing was written.")
            return
        opened = deliver(self.github, proposal, branch)
        self.log(f"opened {opened.html_url}")
        self.log("CI has not started: close and reopen the pull request to start it.")

    def _open_bot_pull_request(self, repository: Repository) -> PullRequest | None:
        return next(
            (
                pr
                for pr in self.github.open_pull_requests()
                # A fork's branch of the same name must not stop the bot.
                if pr.head.repo is not None
                and pr.head.repo.id == repository.id
                and pr.head.ref.startswith(messages.BRANCH_PREFIX)
            ),
            None,
        )

    def _report(self, decision: Decision) -> None:
        for note in decision.notes:
            self.log(note)
        for added in decision.additions:
            runs = ", ".join(map(str, added.runs))
            self.log(f"DECISION main -> flaky: {added.test} (flaky in runs {runs})")
        for move in decision.moves:
            runs = ", ".join(map(str, move.runs))
            issue = "keeps its issue" if move.issue else "needs an issue"
            self.log(f"DECISION flaky -> skip: {move.test} (failed in runs {runs}; {issue})")
        if not decision:
            self.log("DECISION: no change")

    def _preview(self, proposal: Proposal) -> None:
        old = (self.root / QUARANTINE_PATH).read_text(encoding="utf-8")
        new = proposal.new_content(old, proposal.stand_in_issues())
        diff = difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            QUARANTINE_PATH,
            f"{QUARANTINE_PATH} (proposed; issues/0 stands for an issue to find or open)",
            lineterm="",
        )
        for line in diff:
            self.log(line)
        self.log("dry run: nothing was written")
