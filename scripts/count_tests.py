#!/usr/bin/env python3
"""Regenerate the test-count table in README.md from the suites CI runs.

Counts tests without running them:

- Python unit and contract: ``pytest -m "not integration"`` (services, contracts, scripts)
- Integration: ``pytest -m integration``
- Web unit: ``vitest list`` with web/vite.config.ts
- Web components: ``vitest list`` with web/vitest.browser.config.ts
- Test infrastructure: ``pytest tests/infra_tests``
- End to end: ``pytest tests/api tests/ui`` (the canary under tests/canary is left out)

Needs uv, pnpm and installed dependencies (``make setup``). From the repo root:

    uv run python scripts/count_tests.py            # print the table
    uv run python scripts/count_tests.py --write    # replace the marked block
    uv run python scripts/count_tests.py --check    # exit 1 when the block is stale
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
WEB = ROOT / "web"
START = "<!-- test-counts:start -->"
END = "<!-- test-counts:end -->"

# The last summary line. "3/10 tests collected (7 deselected)" counts the 3 that matched.
_PYTEST_SUMMARY = re.compile(r"(?P<shown>\d+)(?:/\d+)? tests? collected")


class CountError(Exception):
    """A collector did not produce a count. The message names the suite, not its output."""


@dataclass(frozen=True)
class Layer:
    name: str
    proves: str
    tool: str
    count: int


@dataclass(frozen=True)
class Suite:
    name: str
    proves: str
    tool: str
    command: tuple[str, ...]
    cwd: Path = ROOT
    kind: str = "pytest"


# The same sets the README table has always described, in pyramid order (wide base first).
SUITES: tuple[Suite, ...] = (
    Suite(
        "Python unit and contract",
        "Rules, message contracts, concurrency in the simulator",
        "pytest",
        ("uv", "run", "pytest", "--collect-only", "-q", "-m", "not integration"),
    ),
    Suite(
        "Integration",
        "Real RabbitMQ, PostgreSQL and Redis",
        "pytest, Testcontainers",
        ("uv", "run", "pytest", "--collect-only", "-q", "-m", "integration"),
    ),
    Suite(
        "Web unit",
        "Stores and logic",
        "Vitest",
        ("pnpm", "exec", "vitest", "list", "--config", "vite.config.ts", "--json"),
        cwd=WEB,
        kind="vitest",
    ),
    Suite(
        "Web components",
        "One test file per component, in a real browser",
        "Vitest browser mode",
        (
            "pnpm",
            "exec",
            "vitest",
            "list",
            "--config",
            "vitest.browser.config.ts",
            "--json",
        ),
        cwd=WEB,
        kind="vitest",
    ),
    Suite(
        "Test infrastructure",
        "The E2E framework's own code and CI tools",
        "pytest",
        (
            "uv",
            "run",
            "--group",
            "e2e",
            "pytest",
            "tests/infra_tests",
            "--collect-only",
            "-q",
        ),
    ),
    Suite(
        "End to end",
        "Critical and happy flows on the whole stack",
        "pytest, Playwright",
        (
            "uv",
            "run",
            "--group",
            "e2e",
            "pytest",
            "tests/api",
            "tests/ui",
            "--collect-only",
            "-q",
        ),
    ),
)


def parse_pytest_summary(output: str) -> int:
    """The number pytest collected, from the last summary line in its output."""
    found = list(_PYTEST_SUMMARY.finditer(output))
    if not found:
        raise CountError("pytest did not report how many tests it collected")
    return int(found[-1].group("shown"))


def _json_document(text: str) -> object:
    start = next((index for index, char in enumerate(text) if char in "{["), -1)
    if start < 0:
        raise CountError("vitest did not print JSON")
    try:
        data, _ = json.JSONDecoder().raw_decode(text[start:])
    except json.JSONDecodeError as error:
        raise CountError("vitest JSON could not be read") from error
    return data


def count_vitest(payload: object) -> int:
    """Count tests in ``vitest list --json`` output.

    Vitest 5 prints a flat list of rows (``name`` and ``file``). An older or wrapped
    document is a list of files whose ``tasks`` nest suites and tests; a node counts
    when its type is ``test``.
    """
    if isinstance(payload, list):
        return sum(_tests_in(item) for item in payload)
    if isinstance(payload, dict):
        modules = payload.get("testModules", payload.get("files"))
        if isinstance(modules, list):
            return sum(_tests_in(module) for module in modules)
    raise CountError("vitest list did not return a list of tests")


def _tests_in(node: object) -> int:
    if not isinstance(node, dict):
        return 0
    children = node.get("tasks")
    nested = sum(_tests_in(child) for child in children) if isinstance(children, list) else 0
    if node.get("type") == "test":
        return nested + 1
    if nested:
        return nested
    # A flat row from `vitest list --json`. A file or suite always has `tasks`.
    if "name" in node and "file" in node:
        return 1
    return 0


def render_table(layers: list[Layer]) -> str:
    lines = [
        "| Layer | What it proves | Tool | Tests |",
        "|---|---|---|---:|",
    ]
    lines.extend(
        f"| {layer.name} | {layer.proves} | {layer.tool} | {layer.count:,} |" for layer in layers
    )
    return "\n".join(lines)


def marked_block(table: str) -> str:
    return f"{START}\n{table}\n{END}"


def replace_marked(text: str, table: str) -> str:
    start = text.find(START)
    end = text.find(END)
    if start < 0 or end < start:
        raise CountError("README.md is missing the test-counts markers")
    # Keep whatever follows the end marker, including its trailing newline.
    after = end + len(END)
    return text[:start] + marked_block(table) + text[after:]


def extract_marked(text: str) -> str:
    start = text.find(START)
    end = text.find(END)
    if start < 0 or end < start:
        raise CountError("README.md is missing the test-counts markers")
    return text[start + len(START) : end].strip()


def _run(command: tuple[str, ...], cwd: Path) -> str:
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv of uv, pnpm and pytest, no shell
            command,
            cwd=cwd,
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as error:
        raise CountError(f"{command[0]} is not on PATH") from error
    if done.returncode != 0:
        raise CountError(f"{command[0]} exited {done.returncode} while counting")
    return done.stdout


def collect_suite(suite: Suite) -> Layer:
    output = _run(suite.command, suite.cwd)
    if suite.kind == "vitest":
        count = count_vitest(_json_document(output))
    else:
        count = parse_pytest_summary(output)
    if count <= 0:
        raise CountError(f"{suite.name} collected no tests")
    return Layer(suite.name, suite.proves, suite.tool, count)


def collect() -> list[Layer]:
    return [collect_suite(suite) for suite in SUITES]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="replace the marked README block")
    mode.add_argument("--check", action="store_true", help="exit 1 when the README block differs")
    args = parser.parse_args(argv)
    try:
        table = render_table(collect())
    except CountError as error:
        print(f"count_tests: {error}", file=sys.stderr)
        return 1
    if args.write:
        README.write_text(replace_marked(README.read_text(), table))
        print(f"updated {README.relative_to(ROOT)}")
        return 0
    if args.check:
        current = extract_marked(README.read_text())
        if current != table:
            print(
                "README.md test counts are stale. Run: uv run python scripts/count_tests.py --write"
            )
            return 1
        print("README.md test counts match.")
        return 0
    print(table)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
