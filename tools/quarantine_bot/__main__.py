"""The command of the job that decides, from the repository root:

    uv run --group e2e python -m tools.quarantine_bot [--dry-run]

It reads GH_TOKEN, a token that can only read, and GITHUB_REPOSITORY. Unless it is a dry run,
a decision with a change is appended to the file GITHUB_OUTPUT names, as ``decision=...``.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import io
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import pytest

from tools.quarantine_bot import messages
from tools.quarantine_bot.bot import QuarantineBot
from tools.quarantine_bot.errors import BotError
from tools.quarantine_bot.github import connect

SUITES: Final = ("tests/e2e/api", "tests/e2e/ui")


class _Collected:
    ids: frozenset[str] = frozenset()

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        self.ids = frozenset(item.nodeid for item in session.items)


def collected_tests(suites: Sequence[str] = SUITES) -> frozenset[str]:
    """Every E2E test id of the checked-out code, cases of parametrized tests included.
    Nothing runs."""
    collected, output = _Collected(), io.StringIO()
    options = ["--collect-only", "-q", "-p", "no:cacheprovider"]
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        code = pytest.ExitCode(pytest.main([*suites, *options], plugins=[collected]))
    if code is not pytest.ExitCode.OK:
        print(output.getvalue(), file=sys.stderr)  # the checkout's own text, no artifact's
        raise BotError(f"the E2E tests cannot be collected ({code.name})")
    return collected.ids


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.quarantine_bot")
    parser.add_argument("--dry-run", action="store_true", help="print the decision only")
    dry_run = parser.parse_args(argv).dry_run
    try:
        # Taken out of the environment, so that the test collection does not see it.
        token = os.environ.pop("GH_TOKEN")
        repository = os.environ["GITHUB_REPOSITORY"]
        output = None if dry_run else Path(os.environ["GITHUB_OUTPUT"])
    except KeyError as missing:
        messages.log(f"error: the environment variable {missing.args[0]} is not set")
        return 1
    try:
        with connect(repository, token) as github:
            bot = QuarantineBot(
                github=github,
                root=Path.cwd(),
                known_tests=collected_tests,
                log=messages.log,
                now=datetime.datetime.now(datetime.UTC),
            )
            decided = bot.run(dry_run=dry_run)
        if output is not None and decided is not None:
            with output.open("a", encoding="utf-8") as outputs:
                outputs.write(f"decision={decided}\n")
    except BotError as error:
        messages.log(f"error: {error}")
        return 1
    except Exception as error:
        # The type only: a message could quote what an artifact or a response held.
        messages.log(f"error: unexpected {type(error).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
