#!/usr/bin/env python3
"""Per-package coverage gate: `coverage json` in, a table out, exit 1 below a floor.

    uv run coverage json && uv run python scripts/check_coverage.py

The floors are in scripts/coverage_floors.toml (policy there): ``[floors]`` for the unit tests,
and with ``--table merged`` those of the unit and integration tests together. The gate fails when:

- a package is below its floor,
- a package in the floors file has no coverage data (renamed, removed or not measured), or
- a measured package has no floor (a new service cannot skip the gate).
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
DEFAULT_FLOORS = HERE / "coverage_floors.toml"
DEFAULT_REPORT = Path("coverage.json")


@dataclass(frozen=True)
class Row:
    package: str
    statements: int | None
    percent: float | None
    floor: float | None
    status: str

    @property
    def ok(self) -> bool:
        return self.status == "OK"


def package_of(path: str) -> str | None:
    """The import package of a measured file: the directory under `src/`."""
    parts = Path(path).parts
    if "src" not in parts:
        return None
    index = parts.index("src")
    return parts[index + 1] if index + 2 < len(parts) else None


def summarize(report: dict[str, Any]) -> dict[str, tuple[int, int]]:
    """Statements and covered statements per package, from the files of a coverage JSON report."""
    totals: dict[str, tuple[int, int]] = {}
    for path, data in report["files"].items():
        package = package_of(path)
        if package is None:
            continue
        summary = data["summary"]
        statements, covered = totals.get(package, (0, 0))
        totals[package] = (
            statements + summary["num_statements"],
            covered + summary["covered_lines"],
        )
    return totals


def _status(percent: float, floor: float | None) -> str:
    if floor is None:
        return "NO FLOOR"
    return "OK" if percent >= floor else "BELOW"


def evaluate(totals: dict[str, tuple[int, int]], floors: dict[str, float]) -> list[Row]:
    rows = []
    for package in sorted(totals.keys() | floors.keys()):
        floor = floors.get(package)
        if package not in totals:
            rows.append(Row(package, None, None, floor, "NO DATA"))
            continue
        statements, covered = totals[package]
        percent = 100.0 * covered / statements if statements else 100.0
        rows.append(Row(package, statements, percent, floor, _status(percent, floor)))
    return rows


def render(rows: list[Row]) -> str:
    def cell(value: float | None, spec: str) -> str:
        return "-" if value is None else format(value, spec)

    width = max([len("package"), *(len(row.package) for row in rows)])
    lines = [f"{'package':<{width}}  {'stmts':>6}  {'covered':>8}  {'floor':>6}  status"]
    for row in rows:
        lines.append(
            f"{row.package:<{width}}  {cell(row.statements, 'd'):>6}  "
            f"{cell(row.percent, '.1f'):>7}%  {cell(row.floor, '.0f'):>5}%  {row.status}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT, help="coverage json file")
    parser.add_argument("--floors", type=Path, default=DEFAULT_FLOORS, help="floors TOML file")
    parser.add_argument("--table", default="floors", help="table of the floors file to check")
    args = parser.parse_args(argv)

    report = json.loads(args.report.read_text())
    floors = tomllib.loads(args.floors.read_text())[args.table]
    rows = evaluate(summarize(report), {name: float(value) for name, value in floors.items()})
    print(render(rows))
    failed = [row for row in rows if not row.ok]
    if failed:
        print(f"\nCoverage gate failed: {', '.join(f'{r.package} ({r.status})' for r in failed)}")
        return 1
    print("\nCoverage gate passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
