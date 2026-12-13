"""The job that decides: it reads, decides and puts the decision out. It writes nothing,
and its token cannot. propose.py carries the decision out in another job."""

from __future__ import annotations

import datetime
import difflib
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path

from tests.infra.policy.quarantine import QuarantineError, load_quarantine
from tools.quarantine_bot import evidence, messages
from tools.quarantine_bot.decision import WINDOW_DAYS, Decision, encode
from tools.quarantine_bot.delivery import Proposal, existing_issue, open_bot_pull_request
from tools.quarantine_bot.errors import BotError
from tools.quarantine_bot.github import GitHub
from tools.quarantine_bot.history import QUARANTINE_PATH, GitHistory
from tools.quarantine_bot.rules import decide


@dataclass(frozen=True)
class QuarantineBot:
    github: GitHub
    root: Path
    """A checkout of main with its whole history."""
    known_tests: Callable[[], Collection[str]]
    """The ids pytest collects from the checkout."""
    log: Callable[[str], None]
    now: datetime.datetime

    def run(self, *, dry_run: bool) -> str | None:
        """The decision for the writer, encoded, or None if it has nothing to do."""
        repository = self.github.repository()
        open_pr = open_bot_pull_request(self.github, repository)
        if open_pr is not None:
            already = messages.already_open(open_pr)
            if not dry_run:
                self.log(f"{already}. Nothing to do.")
                return None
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
            return None
        if dry_run:
            self._preview(
                Proposal(
                    repository, decision, self.root, history.head, self.now.date(), WINDOW_DAYS
                )
            )
            return None
        return encode(decision, history.head)

    def _report(self, decision: Decision) -> None:
        wanted = decision.additions or decision.failing
        issues = self.github.bot_issues() if wanted else []

        def issue_of(test: str) -> str:
            found = existing_issue(issues, test, self.now.date(), WINDOW_DAYS)
            return f"keeps issue #{found.number}" if found else "needs an issue"

        for note in decision.notes:
            self.log(note)
        for added in decision.additions:
            runs = ", ".join(map(str, added.runs))
            self.log(
                f"DECISION main -> flaky: {added.test} "
                f"(flaky in {added.run_count} runs; newest: {runs}; {issue_of(added.test)})"
            )
        for move in decision.moves:
            runs = ", ".join(map(str, move.runs))
            issue = "keeps its issue" if move.issue else "needs an issue"
            self.log(
                f"DECISION flaky -> skip: {move.test} "
                f"(failed in {move.run_count} runs; newest: {runs}; {issue})"
            )
        for failing in decision.failing:
            runs = ", ".join(map(str, failing.runs))
            self.log(
                f"DECISION issue only: {failing.test} "
                f"(failed in {failing.run_count} runs of main; newest: {runs}; "
                f"{issue_of(failing.test)})"
            )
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
        self.log("dry run: nothing is written")
