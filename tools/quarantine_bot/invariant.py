"""The last word on what the bot may do to tests/quarantine.yaml. It compares the old content
with the new right before the new one is written, and allows only:

- entries added after the existing ones, each ``flaky``;
- an existing ``flaky`` entry turned ``skip``, where nothing else of it changes except that
  one issue of this repository may be added to the end of its links.

Nothing is removed, reordered or relaxed, and every comment stays.

It imports nothing of the code that decides or edits, so a bug there cannot also blind it.
"""

from __future__ import annotations

import re
from typing import Any

import yaml


class InvariantViolation(Exception):
    """The message is one of this module's own."""


def check(old: str, new: str, *, repository: str) -> None:
    """Raises ``InvariantViolation`` unless going from ``old`` to ``new`` is allowed."""
    before, after = _entries(old), _entries(new)
    kept = after[: len(before)]
    if [e["test"] for e in kept] != [e["test"] for e in before]:
        raise InvariantViolation("an entry was removed, moved or renamed")
    names = [e["test"] for e in after]
    if len(set(names)) != len(names):
        raise InvariantViolation("a test is listed twice")
    for earlier, later in zip(before, kept, strict=True):
        # repr, so that 1, 1.0 and True are not taken for one another.
        if repr(earlier) != repr(later):
            _check_move(earlier, later, repository)
    if any(entry.get("state") != "flaky" for entry in after[len(before) :]):
        raise InvariantViolation("a new entry is not flaky")
    _check_comments(old, new)


def _check_move(old: dict[str, Any], new: dict[str, Any], repository: str) -> None:
    if (old.get("state"), new.get("state")) != ("flaky", "skip"):
        raise InvariantViolation("an existing entry changed other than from flaky to skip")
    if old.keys() != new.keys() or any(
        repr(old[key]) != repr(new[key]) for key in old if key not in ("state", "links")
    ):
        raise InvariantViolation("a field of an existing entry changed")
    links, longer = old.get("links"), new.get("links")
    if not isinstance(links, list) or not isinstance(longer, list):
        raise InvariantViolation("the links are not a list")
    added = longer[len(links) :]
    issue = re.compile(rf"https://github\.com/{re.escape(repository)}/issues/[0-9]+")
    if longer[: len(links)] != links or len(added) > 1:
        raise InvariantViolation("the links of an existing entry changed")
    if not all(isinstance(link, str) and issue.fullmatch(link) for link in added):
        raise InvariantViolation("a link added to an entry is not an issue of this repository")


def _entries(text: str) -> list[dict[str, Any]]:
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError:
        raise InvariantViolation("the file is not YAML") from None
    if not isinstance(document, dict) or list(document) != ["entries"]:
        raise InvariantViolation("the file must hold the list of entries and nothing else")
    entries = document["entries"]
    if not isinstance(entries, list) or not all(
        isinstance(entry, dict) and isinstance(entry.get("test"), str) for entry in entries
    ):
        raise InvariantViolation("an entry names no test")
    return entries


def _check_comments(old: str, new: str) -> None:
    remaining = iter(_comments(new))
    # Each old comment must be found in the new file, in the same order.
    if not all(comment in remaining for comment in _comments(old)):
        raise InvariantViolation("a comment was removed or changed")


def _comments(text: str) -> list[str]:
    found = (re.search(r"(?:^|\s)(#.*)$", line) for line in text.splitlines())
    return [match[1].rstrip() for match in found if match]
