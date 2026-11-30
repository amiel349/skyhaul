"""Whether the running attempt of a test has failed so far, for fixtures that keep
artifacts only then. Filled in by the artifacts plugin from the setup and call reports."""

from __future__ import annotations

from typing import Final

import pytest

FAILED: Final = pytest.StashKey[bool]()


def has_failed(item: pytest.Item) -> bool:
    return item.stash.get(FAILED, False)
