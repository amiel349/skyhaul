"""What git knows: which commits are on main, and when each quarantine entry last changed.

**A person's decision sticks.** For every test, the history of tests/quarantine.yaml along
main's first parents gives the last commit that added, changed or removed its entry. A run
counts for that test only if the commit the run tested contains that change. So after a
person removes an entry, nothing that was tested before the removal can put it back: not a
run that started before the merge and finished after it, and not a later re-run of an old
one. Commits decide, not clocks.

A version of the file that cannot be read may hide a change a person made, for any test.
After one, only runs of commits that contain the first readable version after it count, for
every test. A history that ends unreadable is refused.

This needs the whole history: a shallow clone is refused.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Final

import yaml

from tools.quarantine_bot.errors import BotError

QUARANTINE_PATH: Final = "tests/quarantine.yaml"
_SHA: Final = re.compile(r"[0-9a-f]{40}")


class GitHistory:
    def __init__(self, root: Path) -> None:
        self._root = root
        self._git_path = shutil.which("git") or "git"
        if self._git("rev-parse", "--is-shallow-repository").strip() != "false":
            raise BotError("the checkout is shallow: the bot needs the whole history")
        self.head = self._git("rev-parse", "HEAD").strip()
        self._last_change, self._readable_since = self._read_history()

    def contains(self, commit: str, ancestor: str) -> bool:
        """True if ``ancestor`` is ``commit`` or one of its ancestors. False for a commit
        this clone does not have."""
        if not (_SHA.fullmatch(commit) and _SHA.fullmatch(ancestor)):
            return False
        return self._run("merge-base", "--is-ancestor", ancestor, commit).returncode == 0

    def on_main(self, commit: str) -> bool:
        return self.contains(self.head, commit)

    def tested_after_last_change(self, commit: str, test: str) -> bool:
        """True if the code of ``commit`` holds the latest change of the entries that cover
        ``test``: its own, and the one for all cases of a parametrized test."""
        keys = {test, test.partition("[")[0]}
        boundaries = [self._readable_since, *(self._last_change.get(key) for key in keys)]
        return all(change is None or self.contains(commit, change) for change in boundaries)

    def _read_history(self) -> tuple[dict[str, str], str | None]:
        """The last change of every entry, and the first readable commit after the latest
        unreadable version, if there was one."""
        commits = self._git(
            "log", "--first-parent", "--reverse", "--format=%H", "HEAD", "--", QUARANTINE_PATH
        ).split()
        latest: dict[str, str] = {}
        before: dict[str, Any] = {}
        readable_since: str | None = None
        gap = False
        for commit in commits:
            after = self._entries_at(commit)
            if after is None:
                gap = True
                continue
            if gap:
                readable_since, gap = commit, False
            for test in before.keys() | after.keys():
                if before.get(test) != after.get(test):
                    latest[test] = commit
            before = after
        if gap:
            raise BotError("the latest version of the quarantine file in git cannot be read")
        return latest, readable_since

    def _entries_at(self, commit: str) -> dict[str, Any] | None:
        shown = self._run("show", f"{commit}:{QUARANTINE_PATH}")
        if shown.returncode != 0:
            return {}  # the commit deleted the file
        try:
            listed = yaml.safe_load(shown.stdout)["entries"]
            entries = {str(entry["test"]): entry for entry in listed}
        # ValueError: PyYAML raises it for a date that does not exist.
        except (yaml.YAMLError, ValueError, KeyError, TypeError):
            return None
        # A test listed twice: which of the two counted cannot be told.
        return entries if len(entries) == len(listed) else None

    def _git(self, *args: str) -> str:
        done = self._run(*args)
        if done.returncode != 0:
            raise BotError(f"git {args[0]} failed")
        return done.stdout

    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - fixed arguments and validated commit ids
            [self._git_path, *args],
            cwd=self._root,
            capture_output=True,
            text=True,
            check=False,
        )
