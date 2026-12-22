"""The per-package coverage gate: grouping, floors, and the two ways a package can be missing."""

from __future__ import annotations

import importlib.util
import json
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "check_coverage", Path(__file__).with_name("check_coverage.py")
)
assert _SPEC
assert _SPEC.loader
check_coverage = importlib.util.module_from_spec(_SPEC)
# A dataclass looks its module up in sys.modules while it is being defined.
sys.modules[_SPEC.name] = check_coverage
_SPEC.loader.exec_module(check_coverage)


def file_entry(statements: int, covered: int) -> dict[str, object]:
    return {"summary": {"num_statements": statements, "covered_lines": covered}}


def status_by_package(rows: list[Any]) -> dict[str, str]:
    return {row.package: row.status for row in rows}


@pytest.mark.parametrize(
    ("path", "package"),
    [
        ("services/api/src/skyhaul_api/app.py", "skyhaul_api"),
        ("contracts/src/skyhaul_contracts/v1/__init__.py", "skyhaul_contracts"),
        ("/abs/checkout/services/x/src/skyhaul_x/sub/mod.py", "skyhaul_x"),
        ("scripts/seed.py", None),
        ("services/api/src/lonely.py", None),
    ],
)
def test_package_of_is_the_directory_under_src(path: str, package: str | None) -> None:
    assert check_coverage.package_of(path) == package


def test_summarize_adds_the_files_of_a_package() -> None:
    report = {
        "files": {
            "services/a/src/pkg_a/one.py": file_entry(10, 5),
            "services/a/src/pkg_a/sub/two.py": file_entry(30, 30),
            "services/b/src/pkg_b/one.py": file_entry(4, 1),
            "scripts/seed.py": file_entry(99, 0),
        }
    }

    assert check_coverage.summarize(report) == {"pkg_a": (40, 35), "pkg_b": (4, 1)}


def test_a_package_at_or_above_its_floor_is_ok() -> None:
    rows = check_coverage.evaluate({"pkg_a": (200, 150)}, {"pkg_a": 75.0})

    assert status_by_package(rows) == {"pkg_a": "OK"}
    assert rows[0].percent == 75.0


def test_a_package_below_its_floor_is_below() -> None:
    rows = check_coverage.evaluate({"pkg_a": (200, 149)}, {"pkg_a": 75.0})

    assert status_by_package(rows) == {"pkg_a": "BELOW"}


def test_a_package_with_a_floor_but_no_data_fails() -> None:
    rows = check_coverage.evaluate({}, {"pkg_gone": 50.0})

    assert status_by_package(rows) == {"pkg_gone": "NO DATA"}


def test_a_package_with_data_but_no_floor_fails() -> None:
    rows = check_coverage.evaluate({"pkg_new": (10, 10)}, {})

    assert status_by_package(rows) == {"pkg_new": "NO FLOOR"}


def run_main(tmp_path: Path, files: dict[str, object], floors: str, *options: str) -> int:
    report = tmp_path / "coverage.json"
    report.write_text(json.dumps({"files": files}))
    floors_file = tmp_path / "floors.toml"
    floors_file.write_text(floors)
    return check_coverage.main(["--report", str(report), "--floors", str(floors_file), *options])


def test_main_exits_zero_and_prints_the_table_when_every_package_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    files = {"services/a/src/pkg_a/one.py": file_entry(10, 9)}

    code = run_main(tmp_path, files, "[floors]\npkg_a = 80\n")

    out = capsys.readouterr().out
    assert code == 0
    assert "pkg_a" in out
    assert "90.0%" in out
    assert "OK" in out


def test_main_exits_one_naming_the_failing_package(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    files = {"services/a/src/pkg_a/one.py": file_entry(10, 5)}

    code = run_main(tmp_path, files, "[floors]\npkg_a = 80\n")

    out = capsys.readouterr().out
    assert code == 1
    assert "pkg_a (BELOW)" in out


def test_the_merged_table_is_checked_instead_of_the_unit_floors(tmp_path: Path) -> None:
    files = {"services/a/src/pkg_a/one.py": file_entry(10, 9)}
    floors = "[floors]\npkg_a = 80\n[merged]\npkg_a = 95\n"

    assert run_main(tmp_path, files, floors) == 0
    assert run_main(tmp_path, files, floors, "--table", "merged") == 1


def test_a_package_is_never_held_lower_by_all_its_tests_than_by_its_unit_tests() -> None:
    tables = tomllib.loads(check_coverage.DEFAULT_FLOORS.read_text())

    assert tables["merged"].keys() == tables["floors"].keys()
    assert all(tables["merged"][name] >= floor for name, floor in tables["floors"].items())
