"""The command the workflow runs, from the repository root:

    uv run --group e2e python -m tools.quarantine_bot [--dry-run]

It reads GH_TOKEN and GITHUB_REPOSITORY, and for a real run GITHUB_RUN_ID and
GITHUB_RUN_ATTEMPT, which name the new branch.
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

import httpx
import pytest

from tools.quarantine_bot import messages
from tools.quarantine_bot.bot import QuarantineBot
from tools.quarantine_bot.errors import BotError
from tools.quarantine_bot.github import RestGitHub

SUITES: Final = ("tests/api", "tests/ui")
TIMEOUT_SECONDS: Final = 30.0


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


def _log(line: str) -> None:
    print(f"quarantine-bot: {line}", flush=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.quarantine_bot")
    parser.add_argument("--dry-run", action="store_true", help="print the decision only")
    dry_run = parser.parse_args(argv).dry_run
    try:
        # Taken out of the environment, so that the test collection never sees it.
        token = os.environ.pop("GH_TOKEN")
        repository = os.environ["GITHUB_REPOSITORY"]
        branch = None
        if not dry_run:
            run, attempt = os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"]
            branch = f"{messages.BRANCH_PREFIX}{run}-{attempt}"
    except KeyError as missing:
        _log(f"error: the environment variable {missing.args[0]} is not set")
        return 1
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "quarantine-bot",
    }
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    try:
        with (
            httpx.Client(base_url=api_url, headers=headers, timeout=TIMEOUT_SECONDS) as api,
            # No headers of the API's: the download address is another host.
            httpx.Client(timeout=TIMEOUT_SECONDS) as downloads,
        ):
            bot = QuarantineBot(
                github=RestGitHub(repository, api, downloads),
                root=Path.cwd(),
                known_tests=collected_tests,
                log=_log,
                now=datetime.datetime.now(datetime.UTC),
            )
            bot.run(dry_run=dry_run, branch=branch)
    except BotError as error:
        _log(f"error: {error}")
        return 1
    except Exception as error:
        # The type only: a message could quote what an artifact or a response held.
        _log(f"error: unexpected {type(error).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
