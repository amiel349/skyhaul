"""Writes a decision into the text of tests/quarantine.yaml.

The text is edited where the YAML parser says each value is, and nowhere else, so comments,
quoting and layout stay as people wrote them. What this module produces is not trusted:
invariant.py checks it before it is written.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import Final

import yaml

from tools.quarantine_bot.errors import BotError

DEFAULT_INDENT: Final = 2


@dataclass(frozen=True)
class NewEntry:
    test: str
    date: str
    reason: str
    """One line of the bot's own words, without a double quote or a backslash."""
    links: tuple[str, ...]


@dataclass(frozen=True)
class SkipMove:
    test: str
    new_link: str | None
    """The issue to add, for an entry that links to none."""


def edit(text: str, additions: Collection[NewEntry], moves: Collection[SkipMove]) -> str:
    if text and not text.endswith("\n"):
        text += "\n"
    for move in moves:
        text = _move_to_skip(text, move)
    if additions:
        text = _append(text, additions)
    return text


def _move_to_skip(text: str, move: SkipMove) -> str:
    for entry in _entries(text).value:
        fields = {key.value: value for key, value in entry.value}
        if fields["test"].value != move.test:
            continue
        state, links = fields["state"], fields["links"]
        edits = [(state.start_mark.index, state.end_mark.index, "skip")]
        if move.new_link is not None:
            last = links.value[-1]
            if links.flow_style:
                at = last.end_mark.index
                edits.append((at, at, f", {move.new_link}"))
            else:
                at = _next_line(text, _end(last))
                indent = " " * links.start_mark.column
                edits.append((at, at, f"{indent}- {move.new_link}\n"))
        # From the end, so that the earlier positions stay true.
        for start, end, replacement in sorted(edits, reverse=True):
            text = text[:start] + replacement + text[end:]
        return text
    raise BotError("an entry to move is not in the quarantine file")


def _append(text: str, additions: Collection[NewEntry]) -> str:
    entries = _entries(text)
    if entries.value and entries.flow_style:
        raise BotError("cannot add to the quarantine file: write its entries as a block list")
    if entries.value:
        indent = entries.start_mark.column
        at = _next_line(text, _end(entries))
    else:  # `entries: []`
        indent = DEFAULT_INDENT
        before = text[: entries.start_mark.index].rstrip(" ")
        text = before + text[entries.end_mark.index :]
        at = _next_line(text, len(before))
    blocks = "".join(_block(entry, " " * indent) for entry in additions)
    return text[:at] + blocks + text[at:]


def _block(entry: NewEntry, indent: str) -> str:
    inner = indent + "  "
    links = "".join(f"{inner}  - {link}\n" for link in entry.links)
    return (
        f"{indent}- test: {entry.test}\n"
        f"{inner}state: flaky\n"
        f"{inner}date: {entry.date}\n"
        f'{inner}reason: "{entry.reason}"\n'
        f"{inner}links:\n{links}"
    )


def _entries(text: str) -> yaml.SequenceNode:
    document = yaml.compose(text, Loader=yaml.SafeLoader)
    if isinstance(document, yaml.MappingNode):
        for key, value in document.value:
            if key.value == "entries" and isinstance(value, yaml.SequenceNode):
                return value
    raise BotError("the quarantine file has no list of entries")


def _end(node: yaml.Node) -> int:
    """Where the node's text ends. The end mark of a block collection lies past the comments
    that follow it, so its last value is asked instead."""
    if isinstance(node, yaml.MappingNode) and not node.flow_style and node.value:
        return _end(node.value[-1][1])
    if isinstance(node, yaml.SequenceNode) and not node.flow_style and node.value:
        return _end(node.value[-1])
    return int(node.end_mark.index)


def _next_line(text: str, end: int) -> int:
    """The start of the line after the last character before ``end``."""
    newline = text.find("\n", len(text[:end].rstrip()))
    return len(text) if newline == -1 else newline + 1
