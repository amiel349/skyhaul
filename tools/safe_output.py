"""Printing text that may hold a secret into a log that others read (the CI job log is
public).

    safe_output.py stack-logs   the last lines of every container of the E2E stack, for a
                                stack that did not start

Text is redacted, then read by the leak check, which shares no code with the redactor. If it
finds anything, or anything here fails, nothing of the text is printed. Standard library only,
so it works when the dependencies could not be installed: ``python3 -m tools.safe_output``.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from typing import Final

from tests.infra.artifacts.leak_check import LeakCheck
from tests.infra.artifacts.redaction import Redactor
from tools.e2e_stack import Stack

TAIL_LINES: Final = 200
USAGE: Final = "usage: python3 -m tools.safe_output stack-logs"


def checked(text: str, secrets: Sequence[str]) -> str:
    """``text`` redacted, or a note that says why it is withheld. ``secrets`` are the known
    values it must not show."""
    redactor = Redactor()
    redactor.register(*secrets)
    leak_check = LeakCheck(redactor)
    lines = [redactor.redact(line) for line in text.splitlines()]
    clean = "\n".join(lines)
    # Line by line too: the check of JSON fields works on whole documents. A container's
    # name and "|" stand before each line of compose's output.
    pieces = (clean, *lines, *(line.partition("| ")[2] for line in lines))
    for piece in pieces:
        if problem := leak_check.problem_in(piece.encode(errors="replace")):
            return f"Output withheld: after redaction it still holds {problem}."
    return clean


def print_checked(text: str, secrets: Sequence[str]) -> None:
    print(checked(text, secrets), file=sys.stderr)


def main(argv: Sequence[str], stack: Stack | None = None) -> int:
    if list(argv) != ["stack-logs"]:
        print(USAGE, file=sys.stderr)
        return 2
    stack = stack or Stack()
    try:
        # The secrets first: without them nothing may be printed.
        secrets = stack.secret_values()
        print_checked(stack.all_logs(TAIL_LINES), secrets)
    except Exception as exc:
        # The type only: nothing that has not been checked reaches the log.
        print(f"Logs withheld: they could not be read and checked ({type(exc).__name__}).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
