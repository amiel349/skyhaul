"""The command of the first job, from the root of a checkout of main:

    uv run --no-sync python -m tools.flaky_agent.pick

It reads GH_TOKEN (which can only read), GITHUB_REPOSITORY, TEST (a test named by hand, or empty),
DRY_RUN and GITHUB_OUTPUT, where it writes ``test`` and ``sha``. No test: nothing to do.

With the argument ``again``, just before Claude starts: fails if another run has settled TEST since
it was picked, because a run may wait hours for the one before it.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from pathlib import Path

from tests.infra.policy.quarantine import QuarantineError, load_quarantine
from tools.flaky_agent.github import GitHub, connect
from tools.flaky_agent.propose import QUARANTINE, git, log_line
from tools.flaky_agent.records import pick, still_open
from tools.quarantine_bot.decision import is_plain_test_id
from tools.quarantine_bot.errors import BotError

Connect = Callable[[str, str], AbstractContextManager[GitHub]]


def choose(root: Path, env: Mapping[str, str], connect: Connect) -> str:
    """The test to work on, or nothing."""
    entries = load_quarantine(root / QUARANTINE, root)
    test = env["TEST"]
    if not test:
        with connect(env["GITHUB_REPOSITORY"], env["GH_TOKEN"]) as github:
            picked = pick(entries, github)
        return picked.test if picked else ""
    if not is_plain_test_id(test):
        raise BotError("TEST is not a test id")
    if not env["DRY_RUN"] and test not in {entry.test for entry in entries}:
        raise BotError("the test has no quarantine entry, so only a dry run can work on it")
    return test


def look_again(root: Path, env: Mapping[str, str], connect: Connect) -> None:
    entries = [e for e in load_quarantine(root / QUARANTINE, root) if e.test == env["TEST"]]
    with connect(env["GITHUB_REPOSITORY"], env["GH_TOKEN"]) as github:
        if not entries or not still_open(entries[0], github):
            raise BotError("another run has settled this test since it was picked")


def main() -> int:
    root = Path.cwd()
    try:
        if sys.argv[1:] == ["again"]:
            look_again(root, os.environ, connect)
            log_line("still to do")
            return 0
        test = choose(root, os.environ, connect)
        sha = git(root, "rev-parse", "HEAD").strip()
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            output.write(f"test={test}\nsha={sha}\n")
    except KeyError as missing:
        log_line(f"error: the environment variable {missing.args[0]} is not set")
        return 1
    except (BotError, QuarantineError) as error:
        log_line(f"error: {error}")
        return 1
    log_line(f"works on {test}" if test else "nothing to do")
    return 0


if __name__ == "__main__":
    sys.exit(main())
