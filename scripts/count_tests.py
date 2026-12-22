#!/usr/bin/env python3
"""Regenerate the test-count table in README.md from the suites CI runs.

- Python unit and contract: ``pytest -m "not integration"`` (collected, not run)
- Integration: ``pytest -m integration`` (collected, not run)
- Web unit: ``vitest run`` with web/vite.config.ts; ``numTotalTests`` (``it.each`` expanded)
- Web components: ``vitest run`` with web/vitest.browser.config.ts; ``numTotalTests``
- Test infrastructure: ``pytest tests/infra_tests`` (collected, not run)
- End to end: ``pytest tests/e2e/api tests/e2e/ui`` (the canary under tests/canary is left out)

``vitest list`` is not used: it counts an ``it.each`` once, and a run counts every case.

Needs uv, pnpm, installed dependencies and the Playwright browser (``make setup``).
From the repo root:

    uv run python scripts/count_tests.py            # print the table
    uv run python scripts/count_tests.py --write    # replace the marked block
    uv run python scripts/count_tests.py --check    # exit 1 when the block is stale

Exit 2 is a tool or README failure (missing markers, a collector that did not run).
Exit 1 is a stale table.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
WEB = ROOT / "web"
START = "<!-- test-counts:start -->"
END = "<!-- test-counts:end -->"
STALE = 1
FAILURE = 2

# The last summary line. "3/10 tests collected (7 deselected)" counts the 3 that matched.
_PYTEST_SUMMARY = re.compile(r"(?P<shown>\d+)(?:/\d+)? tests? collected")


class CountError(Exception):
    """A collector did not produce a count."""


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
        (
            "pnpm",
            "exec",
            "vitest",
            "run",
            "--config",
            "vite.config.ts",
            "--reporter=json",
        ),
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
            "run",
            "--config",
            "vitest.browser.config.ts",
            "--reporter=json",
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
            "tests/e2e/api",
            "tests/e2e/ui",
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
    """The first JSON value whose line starts with ``{`` or ``[`` at column 0.

    A log line such as ``[vite] warn`` also starts with a bracket. ``raw_decode``
    rejects it, and the next such line is tried. Pretty-printed JSON is read from
    the opening line through the rest of the text.
    """
    decoder = json.JSONDecoder()
    starts: list[int] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        if line.startswith("{") or line.startswith("["):
            starts.append(offset)
        offset += len(line)
    if not starts:
        raise CountError("vitest did not print JSON")
    last_error: json.JSONDecodeError | None = None
    for start in starts:
        try:
            data, _end = decoder.raw_decode(text[start:])
        except json.JSONDecodeError as error:
            last_error = error
            continue
        return data
    raise CountError("vitest JSON could not be read") from last_error


def count_vitest_report(payload: object) -> int:
    """``numTotalTests`` from ``vitest run --reporter=json``.

    That total expands ``it.each``. ``vitest list`` does not, so a listing is not used.
    """
    if isinstance(payload, dict) and isinstance(payload.get("numTotalTests"), int):
        total = payload["numTotalTests"]
        return total
    raise CountError("vitest report has no numTotalTests")


def count_vitest(payload: object) -> int:
    """Count rows in ``vitest list --json``.

    One ``it.each`` is one row here, however many cases it runs. The README uses
    :func:`count_vitest_report` instead.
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


def _last_line(text: str) -> str:
    for line in reversed(text.splitlines()):
        if line.strip():
            return line.strip()[:200]
    return ""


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
        detail = f"{command[0]} exited {done.returncode} while counting"
        # Vitest prints assertion failures on stdout, so stderr is often empty.
        hint = _last_line(done.stderr) or _last_line(done.stdout)
        if hint:
            detail = f"{detail}: {hint}"
        raise CountError(detail)
    return done.stdout


def _vitest_total(suite: Suite) -> int:
    with tempfile.NamedTemporaryFile(
        prefix="vitest-count-", suffix=".json", delete=False
    ) as handle:
        path = Path(handle.name)
    try:
        _run((*suite.command, "--outputFile", str(path)), suite.cwd)
        report = path.read_text(encoding="utf-8")
    finally:
        path.unlink(missing_ok=True)
    return count_vitest_report(_json_document(report))


def _count(suite: Suite) -> int:
    if suite.kind == "vitest":
        return _vitest_total(suite)
    return parse_pytest_summary(_run(suite.command, suite.cwd))


def collect_suite(suite: Suite) -> Layer:
    try:
        count = _count(suite)
    except CountError as error:
        raise CountError(f"{suite.name}: {error}") from error
    if count <= 0:
        raise CountError(f"{suite.name}: collected no tests")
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
        if args.write:
            README.write_text(
                replace_marked(README.read_text(encoding="utf-8"), table),
                encoding="utf-8",
            )
            print(f"updated {README}")
            return 0
        if args.check:
            current = extract_marked(README.read_text(encoding="utf-8"))
            if current != table:
                print(
                    "README.md test counts are stale. "
                    "Run: uv run python scripts/count_tests.py --write",
                    file=sys.stderr,
                )
                return STALE
            print("README.md test counts match.")
            return 0
    except CountError as error:
        print(f"count_tests: {error}", file=sys.stderr)
        return FAILURE
    print(table)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
