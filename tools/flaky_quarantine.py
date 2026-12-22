"""Is any E2E test quarantined as flaky? The CI flaky job asks before it starts a stack.

    uv run --group e2e python -m tools.flaky_quarantine

Prints ``any=true`` or ``any=false`` (for $GITHUB_OUTPUT). It asks the framework itself:
pytest collects the suites with ``--skyhaul-set=flaky``, so tests/quarantine.yaml and markers
written on a test both count, and a ``skip`` wins over ``flaky``, as in a real run. Nothing
runs and no stack is needed. A collection that fails is an error, never "none".
"""

from __future__ import annotations

import contextlib
import io
import sys
from collections.abc import Sequence
from typing import Final

import pytest

SUITES: Final = ("tests/e2e/api", "tests/e2e/ui")


class _Selected:
    count = 0

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        self.count = len(session.items)


def main(suites: Sequence[str] = SUITES) -> int:
    selected, output = _Selected(), io.StringIO()
    options = ["--collect-only", "-q", "--skyhaul-set=flaky", "-p", "no:cacheprovider"]
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
        code = pytest.ExitCode(pytest.main([*suites, *options], plugins=[selected]))
    # "No tests collected" is how a flaky run with nothing quarantined ends.
    if code not in (pytest.ExitCode.OK, pytest.ExitCode.NO_TESTS_COLLECTED):
        # Collection reads no settings and no secret: its output is safe to show.
        print(output.getvalue(), file=sys.stderr)
        print(f"flaky-quarantine: collection failed ({code.name})", file=sys.stderr)
        return 1
    print(f"{selected.count} test(s) quarantined as flaky", file=sys.stderr)
    print(f"any={'true' if selected.count else 'false'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or SUITES))
