"""The command of the job that writes, from the root of a checkout of main:

    uv sync --locked --only-group quarantine-writer
    uv run --no-sync python -m tools.quarantine_bot.propose

It reads DECISION (what the job that decided put out), GH_TOKEN, GITHUB_REPOSITORY,
GITHUB_RUN_ID and GITHUB_RUN_ATTEMPT.

This process holds a token that can write. It installs only what it imports, and it never
collects tests or imports pytest, tests/conftest.py or a plugin: of tests/ it uses the reader
of the quarantine file alone, which reads test files as text. DECISION is untrusted
(decision.py). The checkout is the default branch, never a commit the decision names; the
decision is carried out only if that checkout is the commit it was made for.
"""

from __future__ import annotations

import datetime
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from tests.infra.policy.quarantine import QuarantineError, load_quarantine
from tools.quarantine_bot import decision, messages
from tools.quarantine_bot.delivery import Proposal, deliver, open_bot_pull_request
from tools.quarantine_bot.errors import BotError
from tools.quarantine_bot.github import GitHub, connect
from tools.quarantine_bot.history import QUARANTINE_PATH


def propose(
    github: GitHub,
    root: Path,
    encoded: str,
    *,
    branch: str,
    today: datetime.date,
    log: Callable[[str], None],
) -> None:
    received = decision.parse(encoded)
    repository = github.repository()
    if (open_pr := open_bot_pull_request(github, repository)) is not None:
        log(messages.already_open(open_pr) + ". Nothing was written.")
        return
    if _head(root) != received.base_sha:
        raise BotError("the checkout is not the commit the decision was made for: start a new run")
    try:
        entries = load_quarantine(root / QUARANTINE_PATH, root)
    except QuarantineError as error:
        raise BotError(str(error)) from None
    chosen = decision.resolve(received, entries)
    proposal = Proposal(repository, chosen, root, received.base_sha, today, decision.WINDOW_DAYS)
    # deliver() checks that main's tip is still the base before it writes.
    delivered = deliver(github, proposal, branch)
    for link in delivered.failing_issues:
        log(f"issue of a failing test: {link}")
    if (opened := delivered.pull_request) is not None:
        log(f"opened {opened.html_url}")
        log(f"its CI waits for approval: {messages.HOW_TO_START_CI}")


def _head(root: Path) -> str:
    done = subprocess.run(  # noqa: S603 - fixed arguments
        [shutil.which("git") or "git", "rev-parse", "HEAD"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        raise BotError("git rev-parse failed")
    return done.stdout.strip()


def main() -> int:
    try:
        token = os.environ.pop("GH_TOKEN")
        repository, encoded = os.environ["GITHUB_REPOSITORY"], os.environ["DECISION"]
        run, attempt = os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"]
    except KeyError as missing:
        messages.log(f"error: the environment variable {missing.args[0]} is not set")
        return 1
    try:
        with connect(repository, token) as github:
            propose(
                github,
                Path.cwd(),
                encoded,
                branch=messages.branch_name(run, attempt),
                today=datetime.datetime.now(datetime.UTC).date(),
                log=messages.log,
            )
    except BotError as error:
        messages.log(f"error: {error}")
        return 1
    except Exception as error:
        # The type only: a message could quote what the decision or a response held.
        messages.log(f"error: unexpected {type(error).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
