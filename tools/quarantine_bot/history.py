"""What git knows: which commits are on main, and when each quarantine entry last changed.

**A person's decision sticks.** For every test, the history of tests/quarantine.yaml along
main's first parents gives the last commit that added, changed or removed its entry. A run
counts for that test only if the commit the run tested contains that change. So after a
person removes an entry, nothing that was tested before the removal can put it back: not a
run that started before the merge and finished after it, and not a later re-run of an old
one. Commits decide, not clocks.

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
        self._last_change = self._last_changes()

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
        changes = (self._last_change.get(key) for key in {test, test.partition("[")[0]})
        return all(change is None or self.contains(commit, change) for change in changes)

    def _last_changes(self) -> dict[str, str]:
        commits = self._git(
            "log", "--first-parent", "--reverse", "--format=%H", "HEAD", "--", QUARANTINE_PATH
        ).split()
        latest: dict[str, str] = {}
        before: dict[str, Any] = {}
        for commit in commits:
            after = self._entries_at(commit)
            if after is None:
                # Unreadable: its changes count as made by the next readable version, which
                # is later and so excludes more runs.
                continue
            for test in before.keys() | after.keys():
                if before.get(test) != after.get(test):
                    latest[test] = commit
            before = after
        return latest

    def _entries_at(self, commit: str) -> dict[str, Any] | None:
        shown = self._run("show", f"{commit}:{QUARANTINE_PATH}")
        if shown.returncode != 0:
            return {}  # the commit deleted the file
        try:
            document = yaml.safe_load(shown.stdout)
            return {str(entry["test"]): entry for entry in document["entries"]}
        except (yaml.YAMLError, KeyError, TypeError):
            return None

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
