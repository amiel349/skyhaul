"""What a wait raises when the state it waits for never arrives. Here, not in ``tests/infra``,
because the client's event listener waits too, and the client imports nothing from the E2E
framework (``tests/infra_tests/test_layers.py``)."""

from __future__ import annotations


class WaitTimeout(AssertionError):
    """The state never arrived. An assertion error: the system did not do what was expected."""
