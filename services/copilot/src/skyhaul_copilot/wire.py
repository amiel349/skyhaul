"""JSON input shared by chat requests and model responses."""

from typing import Any


def unique_members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    parsed = dict(pairs)
    if len(parsed) != len(pairs):
        raise ValueError("duplicate JSON member")
    return parsed
