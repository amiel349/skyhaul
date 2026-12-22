"""Which test does a pull request ask to stress? Reads its comments (the JSON of GitHub's
issue comments API, one list per page as ``gh api --paginate --slurp`` gives it) from stdin and
prints TEST and RUNS for $GITHUB_ENV.

    Stress: tests/e2e/api/test_drones.py::TestRegisteredDrone
    Stress:20 web/src/stores/selection.test.ts::selection store

The last such line of the last such comment wins. The repository is public, so only comments of
people with write access count. tools/stress.py checks the id and the number; this module
only guarantees that each value is one line. Standard library only.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterable
from typing import Any, Final

TRUSTED: Final = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
REQUEST: Final = re.compile(r"Stress:([0-9]*)[ \t]+(\S[^\r\n]*?)[ \t]*")


def find_request(comments: Iterable[dict[str, Any]]) -> tuple[str, str] | None:
    """(test id, runs) of the newest request; comments come oldest first."""
    found = None
    for comment in comments:
        if comment.get("author_association") not in TRUSTED:
            continue
        fenced = False
        for line in str(comment.get("body") or "").splitlines():
            if line.lstrip().startswith(("```", "~~~")):
                fenced = not fenced  # an example in a code block is not a request
            elif not fenced and (match := REQUEST.fullmatch(line)):
                found = match[2], match[1]
    return found


def main() -> int:
    found = find_request(c for page in json.load(sys.stdin) for c in page)
    if found is None:
        print(
            "stress: error: no comment of a person with write access has a line "
            "'Stress: <test id>' or 'Stress:20 <test id>'",
            file=sys.stderr,
        )
        return 1
    test, runs = found
    print(f"TEST={test}\nRUNS={runs}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
