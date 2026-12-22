"""Run one test many times in a row, to prove that a flaky test is fixed.

    make stress TEST=tests/e2e/api/test_commands.py::TestCommands::test_x RUNS=20
    make stress TEST=web/src/components/MissionPanel.test.ts::"ignores an old save"

Every run is a process of its own, without retries. One failing run fails the whole thing, and
so does a run in which no test ran: a mistyped id must never look like a proof. Quarantined
tests run too. An E2E test needs the stack (make e2e-up).

TEST and RUNS come from the environment. They are passed on as arguments, never through a
shell.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from xml.etree import ElementTree

DEFAULT_RUNS: Final = 20
MAX_RUNS: Final = 500
E2E: Final = ("tests/e2e/api/", "tests/e2e/ui/")
BROWSER: Final = re.compile(r"src/(components|views)/[A-Z][^/]*\.test\.ts|src/App\.test\.ts")


class StressError(Exception):
    """The request is wrong, or a run ran nothing."""


@dataclass(frozen=True)
class Target:
    path: str
    """From the repository root."""
    name: str
    """What follows ``::``; may be empty."""


def parse_target(test: str, root: Path) -> Target:
    path, _, name = test.partition("::")
    if path.startswith("./") or "//" in path or "/../" in path:
        # The workflow picks its setup from the start of the path as typed.
        raise StressError("TEST must be a plain path from the repository root, without ./ or ..")
    resolved = (root / path).resolve()
    if not path or path.startswith("-") or not resolved.is_relative_to(root.resolve()):
        raise StressError("TEST must start with the path of a test file of this repository")
    if not resolved.is_file():
        raise StressError(f"no such test file: {path!r}")
    return Target(resolved.relative_to(root.resolve()).as_posix(), name)


def parse_runs(text: str) -> int:
    if not text:
        return DEFAULT_RUNS
    if not text.isdecimal() or not 1 <= int(text) <= MAX_RUNS:
        raise StressError(f"RUNS must be a number from 1 to {MAX_RUNS}")
    return int(text)


def command(target: Target, report: Path, root: Path) -> tuple[list[str], Path]:
    """The command of one run and the folder to run it in."""
    if target.path.startswith("web/"):
        file = target.path.removeprefix("web/")
        config = ["--config", "vitest.browser.config.ts"] if BROWSER.fullmatch(file) else []
        name = ["-t", re.escape(target.name)] if target.name else []
        reporters = ["--reporter=default", "--reporter=json", f"--outputFile.json={report}"]
        return ["pnpm", "exec", "vitest", "run", *config, file, *name, *reporters], root / "web"
    test = f"{target.path}::{target.name}" if target.name else target.path
    pytest = ["uv", "run", "--group", "e2e", "pytest", test, f"--junitxml={report}"]
    if target.path.startswith(E2E):
        stack = [sys.executable, "tools/e2e_stack.py", "run", "--"]
        return [*stack, *pytest, "--skyhaul-set=all"], root
    return pytest, root


def tests_run(target: Target, report: Path) -> int:
    """How many tests of the run passed or failed: skipped ones prove nothing."""
    try:
        if target.path.startswith("web/"):
            document = json.loads(report.read_text(encoding="utf-8"))
            return int(document["numPassedTests"]) + int(document["numFailedTests"])
        suites = ElementTree.parse(report).getroot().iter("testsuite")  # noqa: S314 - our own file
        return sum(int(s.attrib["tests"]) - int(s.attrib["skipped"]) for s in suites)
    except (OSError, ValueError, KeyError, ElementTree.ParseError):
        return 0


Run = Callable[[list[str], Path, Mapping[str, str]], int]


def _run(argv: list[str], cwd: Path, env: Mapping[str, str]) -> int:
    return subprocess.run(argv, cwd=cwd, env=env, check=False).returncode  # noqa: S603 - no shell


def stress(
    target: Target, runs: int, root: Path, *, run: Run = _run, log: Callable[[str], None] = print
) -> int:
    """How many of the runs failed."""
    env = {**os.environ, "E2E_RETRIES": ""}
    failed: list[int] = []
    with tempfile.TemporaryDirectory() as directory:
        for number in range(1, runs + 1):
            report = Path(directory) / f"run-{number}.report"
            argv, cwd = command(target, report, root)
            log(f"stress: run {number} of {runs}")
            code = run(argv, cwd, env)
            ran = tests_run(target, report)
            if code == 0 and ran == 0:
                raise StressError("no test ran: check the test id")
            if code != 0:
                if number == 1 and ran == 0:
                    raise StressError("the first run ran no test: see its output above")
                failed.append(number)
    if failed:
        log(f"stress: FAILED {len(failed)} of {runs} runs; the first was run {failed[0]}")
    else:
        log(f"stress: all {runs} runs passed")
    return len(failed)


def main() -> int:
    root = Path.cwd()
    try:
        target = parse_target(os.environ.get("TEST", ""), root)
        return 1 if stress(target, parse_runs(os.environ.get("RUNS", "")), root) else 0
    except StressError as error:
        print(f"stress: error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
