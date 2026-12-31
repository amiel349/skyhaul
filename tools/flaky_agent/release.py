"""Takes one entry out of the text of tests/quarantine.yaml, and changes nothing else of it."""

from __future__ import annotations

import yaml

from tools.quarantine_bot.errors import BotError


def without(text: str, test: str) -> str:
    """Every line outside the entry stays as it is, comments included."""
    listed = _listed(text)
    if [entry.get("test") for entry in listed].count(test) != 1:
        raise BotError("the quarantine file does not hold the entry once")
    document = yaml.compose(text, Loader=yaml.SafeLoader)
    entries = document.value[0][1] if isinstance(document, yaml.MappingNode) else None
    if not isinstance(entries, yaml.SequenceNode) or entries.flow_style:
        raise BotError("write the entries of the quarantine file as a block list")
    lines = text.splitlines(keepends=True)
    index = [entry.get("test") for entry in listed].index(test)
    start = entries.value[index].start_mark.line
    end = _last_line(entries.value[index]) + 1
    new = "".join([*lines[:start], *lines[end:]])
    if len(listed) == 1:
        at = entries.start_mark.line - 1
        if lines[at].strip() != "entries:":
            raise BotError("the quarantine file is not laid out as expected")
        new = "".join([*lines[:at], "entries: []\n", *lines[at + 1 : start], *lines[end:]])
    # Read again, by other code than what edited it.
    if _listed(new) != [entry for entry in listed if entry["test"] != test]:
        raise BotError("taking the entry out changed another one")
    return new


def _listed(text: str) -> list[dict[str, object]]:
    document = yaml.safe_load(text)
    if not isinstance(document, dict) or list(document) != ["entries"]:
        raise BotError("the quarantine file must hold the list of entries and nothing else")
    entries = document["entries"]
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise BotError("the quarantine file must hold a list of entries")
    return entries


def _last_line(node: yaml.Node) -> int:
    """The mark of a block collection's end lies past what follows it, so its last value is
    asked."""
    if isinstance(node, yaml.MappingNode) and not node.flow_style and node.value:
        return _last_line(node.value[-1][1])
    if isinstance(node, yaml.SequenceNode) and not node.flow_style and node.value:
        return _last_line(node.value[-1])
    end = node.end_mark
    return int(end.line if end.column else end.line - 1)
