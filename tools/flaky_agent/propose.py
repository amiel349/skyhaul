"""The command of the job that writes, from the root of a checkout of the commit that was worked
on (docs/architecture/m6-flaky-agent.md, "Jobs and trust"):

    uv sync --locked --only-group quarantine-writer
    uv run --no-sync python -m tools.flaky_agent.propose

It reads DECISION (what the job with Claude put out), TEST (what the first job picked), GH_TOKEN,
GITHUB_REPOSITORY, GITHUB_SERVER_URL, GITHUB_RUN_ID and GITHUB_RUN_ATTEMPT.

DECISION is untrusted, and empty if that job broke. Its patch goes through the guard again here,
which reads the files as text. Nothing of it is imported, collected or run. What the pull request
says has changed is read from the patch too: only the reviewer's answers come from DECISION.

The order keeps a failure recoverable: everything is checked before the first write, the branch
appears only when its commit is complete, and the comment that ends the entry comes last. If the
pull request cannot be opened, the comment names the branch. A night whose decision is refused
leaves a comment as well, without a word of the decision, or it would come again every night.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from tests.client.redaction import Redactor
from tests.infra.artifacts.leak_check import LeakCheck, UnsafeArtifact
from tests.infra.policy.quarantine import QuarantineEntry, QuarantineError, load_quarantine
from tools.flaky_agent import texts
from tools.flaky_agent.github import GitHub, connect
from tools.flaky_agent.guard import Change, DiffError, changes_since, judged, problems_in
from tools.flaky_agent.handed import Handed, HandedError, Outcome, parse
from tools.flaky_agent.records import BRANCH_PREFIX, issue_number, issue_title, key
from tools.flaky_agent.release import without
from tools.quarantine_bot.errors import BotError
from tools.quarantine_bot.github import GitHubError, PullRequestsNotAllowed

QUARANTINE: Final = "tests/quarantine.yaml"


def propose(
    github: GitHub, root: Path, encoded: str, *, test: str, run: str, run_url: str,
    log: Callable[[str], None],
) -> None:  # fmt: skip
    entries = load_quarantine(root / QUARANTINE, root)
    entry = next((entry for entry in entries if entry.test == test), None)
    if entry is None:
        # A run by hand on a test that is not in quarantine: there is nothing to release.
        raise BotError("the test has no quarantine entry: a run by hand on it is a dry run")
    repository = github.repository()
    issue = issue_number(entry, repository.full_name, github.bot_issues())
    try:
        comment = _settle(
            github, root, encoded, entry, issue, run=run, run_url=run_url,
            base=repository.default_branch, log=log,
        )  # fmt: skip
    except Exception:
        _tell(github, entry, issue, texts.not_handed_on(entry, run_url))
        log(f"reported {Outcome.NOT_HANDED_ON}")
        raise
    _tell(github, entry, issue, comment)


def _settle(
    github: GitHub, root: Path, encoded: str, entry: QuarantineEntry, issue: int | None, *,
    run: str, run_url: str, base: str, log: Callable[[str], None],
) -> str:  # fmt: skip
    """Opens the pull request, if there is a fix. The comment for the entry's issue."""
    handed = parse(encoded)
    if handed.test != entry.test:
        raise BotError("the decision is about another test than the one that was picked")
    opened = None
    if handed.outcome is Outcome.PROVEN:
        changes = _applied(root, handed)
        shown = judged(changes)
        files = _files(root, changes, entry.test)
        try:
            body = _checked(texts.pull_request_body(handed, shown, issue, run_url))
        except texts.TooLongError:
            handed = handed.model_copy(update={"outcome": Outcome.TOO_LARGE})
        else:
            title = _checked(texts.title(handed.test, shown))
            branch = f"{BRANCH_PREFIX}{key(entry)}-{run}"
            commit = github.create_commit(
                files, parent=git(root, "rev-parse", "HEAD").strip(),
                message=texts.commit_message(title),
            )  # fmt: skip
            github.create_branch(branch, sha=commit)
            opened = _open(github, title, body, branch, base)
            log(opened)
    log(f"the night ended: {handed.outcome}")
    return _checked(texts.report(handed, entry, run_url, opened))


def _applied(root: Path, handed: Handed) -> list[Change]:
    """What the patch changes, after the guard has read it."""
    if git(root, "status", "--porcelain").strip():
        raise BotError("the checkout is not clean")
    git(root, "apply", "--index", "-", given=handed.patch)
    changes = changes_since(root)
    if problems := problems_in(changes):
        raise BotError(f"the guard refuses the patch: {len(problems)} problem(s)")
    return changes


def _files(root: Path, changes: Sequence[Change], test: str) -> dict[str, str]:
    """The new content of every file of the pull request."""
    files = {change.path: change.new for change in changes if change.new is not None}
    quarantine = root / QUARANTINE
    files[QUARANTINE] = without(quarantine.read_text(encoding="utf-8"), test)
    quarantine.write_text(files[QUARANTINE], encoding="utf-8")
    load_quarantine(quarantine, root)
    for content in files.values():
        _checked(content)
    return files


def _open(github: GitHub, title: str, body: str, branch: str, base: str) -> str:
    try:
        opened = github.create_pull_request(title=title, head=branch, base=base, body=body)
    except PullRequestsNotAllowed:
        why = 'the setting "Allow GitHub Actions to create and approve pull requests" is off'
    except GitHubError:
        why = "GitHub did not confirm it. Look for one first"
    else:
        return f"Pull request #{opened.number}."
    return f"The pull request was not opened: {why}. The fix is on the branch `{branch}`."


def _tell(github: GitHub, entry: QuarantineEntry, issue: int | None, comment: str) -> None:
    if issue is None:
        github.create_issue(issue_title(entry.test), comment)
    else:
        github.comment(issue, comment)


def _checked(text: str) -> str:
    """The first job redacted it. This job has no reason to believe that."""
    LeakCheck(Redactor()).require_clean(text.encode(), "a text for GitHub")
    return text


def git(root: Path, *arguments: str, given: str | None = None) -> str:
    done = subprocess.run(  # noqa: S603 - no shell
        [shutil.which("git") or "git", "-c", "core.hooksPath=/dev/null", *arguments],
        cwd=root, input=given, capture_output=True, text=True, check=False, timeout=60,
    )  # fmt: skip
    if done.returncode != 0:
        raise BotError(f"git {arguments[0]} failed")
    return done.stdout


def log_line(line: str) -> None:
    print(f"flaky-agent: {line}", flush=True)


def main() -> int:
    try:
        token = os.environ.pop("GH_TOKEN")
        repository, encoded = os.environ["GITHUB_REPOSITORY"], os.environ["DECISION"]
        test, server = os.environ["TEST"], os.environ["GITHUB_SERVER_URL"]
        run, attempt = os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"]
    except KeyError as missing:
        log_line(f"error: the environment variable {missing.args[0]} is not set")
        return 1
    try:
        with connect(repository, token) as github:
            propose(
                github, Path.cwd(), encoded, test=test, run=f"{run}-{attempt}",
                run_url=f"{server}/{repository}/actions/runs/{run}", log=log_line,
            )  # fmt: skip
    except (BotError, HandedError, DiffError, QuarantineError) as error:
        log_line(f"error: {error}")
        return 1
    except UnsafeArtifact:
        log_line("error: a text may hold a credential, so nothing more was written")
        return 1
    except Exception as error:
        # The type only: a message could quote what the decision held.
        log_line(f"error: unexpected {type(error).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
