"""The README test-count table: parsing collectors and splicing the marked block."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "count_tests", Path(__file__).with_name("count_tests.py")
)
assert _SPEC is not None
assert _SPEC.loader is not None
count_tests = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = count_tests
_SPEC.loader.exec_module(count_tests)


def test_pytest_summary_uses_the_matched_count_not_the_total() -> None:
    output = "\n".join(
        [
            "services/api/tests/test_health.py::test_live",
            "3/10 tests collected (7 deselected) in 1.20s",
        ]
    )
    assert count_tests.parse_pytest_summary(output) == 3


def test_pytest_summary_accepts_the_singular_line() -> None:
    assert count_tests.parse_pytest_summary("1 test collected in 0.01s\n") == 1


def test_pytest_summary_ignores_an_earlier_line() -> None:
    output = "1 test collected in a name\n12 tests collected in 0.40s\n"
    assert count_tests.parse_pytest_summary(output) == 12


def test_pytest_summary_fails_when_there_is_no_summary() -> None:
    with pytest.raises(count_tests.CountError):
        count_tests.parse_pytest_summary("collected nothing useful\n")


def test_vitest_flat_rows_each_count_as_one_test() -> None:
    payload = [
        {"name": "suite > one", "file": "/web/a.test.ts"},
        {"name": "suite > two", "file": "/web/a.test.ts"},
    ]
    assert count_tests.count_vitest(payload) == 2


def test_vitest_nested_document_counts_tests_and_not_suites() -> None:
    payload = {
        "testModules": [
            {
                "tasks": [
                    {"type": "test", "name": "plain"},
                    {
                        "type": "suite",
                        "name": "group",
                        "tasks": [
                            {"type": "test", "name": "nested"},
                            {"type": "test", "name": "also"},
                        ],
                    },
                ]
            }
        ]
    }
    assert count_tests.count_vitest(payload) == 3


def test_vitest_rejects_a_shape_it_does_not_know() -> None:
    with pytest.raises(count_tests.CountError):
        count_tests.count_vitest({"version": "5"})


def test_json_document_ignores_a_log_line_before_the_payload() -> None:
    text = "vite warmed up\n" + json.dumps([{"name": "a", "file": "a.test.ts"}]) + "\n"
    assert count_tests.count_vitest(count_tests._json_document(text)) == 1


def test_table_renders_thousands_separators() -> None:
    table = count_tests.render_table(
        [count_tests.Layer("Python unit and contract", "Rules", "pytest", 1062)]
    )
    assert "| Python unit and contract | Rules | pytest | 1,062 |" in table
    assert table.startswith("| Layer | What it proves | Tool | Tests |")


def test_replace_marked_keeps_the_text_around_the_block() -> None:
    readme = f"Intro\n\n{count_tests.START}\n| old |\n{count_tests.END}\n\nAfter\n"
    updated = count_tests.replace_marked(readme, "| Layer |\n|---|")
    assert updated.startswith("Intro\n\n")
    assert updated.endswith("\n\nAfter\n")
    assert count_tests.extract_marked(updated) == "| Layer |\n|---|"


def test_replace_marked_fails_when_the_markers_are_missing() -> None:
    with pytest.raises(count_tests.CountError):
        count_tests.replace_marked("# Skyhaul\n", "| x |")
