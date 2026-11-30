from __future__ import annotations

from playwright.sync_api import Locator


class Chip:
    """A status chip (``StatusChip``): the state in words."""

    def __init__(self, root: Locator) -> None:
        self.text = root
        """Assert on it: ``expect(chip.text).to_have_text("ACKED")``."""
