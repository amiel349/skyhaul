"""The checkout the agent works in: a git worktree of its own, so nothing it edits or resets is
anyone's work, and no file that git does not track (``.env.e2e``) is in it.

Its starting point can differ from the commit it was made from: a trial case is applied, and
what would give the answer away is removed. That is committed there first, so that the diff the
guard reads is only the agent's own.
"""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from tools.flaky_agent.guard import Change, changes_since, judged, problems_in, ruff_problems
from tools.flaky_agent.guard import Judged as Judged

GIT_TIMEOUT = 120.0
IDENTITY = ("-c", "user.name=flaky-agent", "-c", "user.email=flaky-agent@localhost")


class WorkspaceError(Exception):
    """git could not do what was asked."""


@dataclass(frozen=True)
class Workspace:
    root: Path

    def changes(self) -> list[Change]:
        return changes_since(self.root)

    def problems(self) -> list[str]:
        """What the guard refuses, or what ruff finds in a diff the guard lets through."""
        changes = self.changes()
        return problems_in(changes) or ruff_problems(self.root, [c.path for c in changes])

    def judged(self) -> list[Judged]:
        return judged(self.changes())

    def patch(self) -> str:
        """Of tracked files only. The guard refuses a diff that has others, and one with a file
        that is not UTF-8, so only a refused patch can differ from the bytes it stands for."""
        return _git(self.root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "HEAD")

    def reset(self) -> None:
        """Back to the starting point, for the next attempt."""
        _git(self.root, "reset", "--quiet", "--hard", "HEAD")
        _git(self.root, "clean", "--quiet", "-ffdx")


@contextmanager
def workspace(
    repository: Path, *, case: Path | None = None, hidden: Sequence[str] = ()
) -> Iterator[Workspace]:
    """A new worktree of the repository's current commit, removed at the end."""
    with tempfile.TemporaryDirectory(prefix="skyhaul-flaky-work-") as directory:
        root = Path(directory) / "checkout"
        _git(repository, "worktree", "add", "--quiet", "--detach", str(root), "HEAD")
        try:
            if case is not None:
                _git(root, "apply", "--index", str(case.resolve()))
            if hidden:
                _git(root, "rm", "--quiet", "-r", "--", *hidden)
            if case is not None or hidden:
                _git(root, *IDENTITY, "commit", "--quiet", "--no-verify", "-m", "start")
            yield Workspace(root)
        finally:
            _git(repository, "worktree", "remove", "--force", str(root))


def _git(root: Path, *arguments: str) -> str:
    done = subprocess.run(  # noqa: S603 - no shell
        ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", *arguments],  # noqa: S607
        cwd=root, capture_output=True, encoding="utf-8", errors="backslashreplace", check=False,
        timeout=GIT_TIMEOUT,
    )  # fmt: skip
    if done.returncode != 0:
        raise WorkspaceError(f"git: {done.stderr.strip()[-500:]}")
    return done.stdout
