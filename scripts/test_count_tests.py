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


def test_a_parametrized_report_counts_every_case() -> None:
    # eta.test.ts is one it.each row in `vitest list` and 22 cases when it runs.
    listed = [{"name": "eta > $name", "file": "/web/src/eta/eta.test.ts"}]
    report = {"numTotalTests": 22, "testResults": [{"name": "eta.test.ts"}]}
    assert count_tests.count_vitest(listed) == 1
    assert count_tests.count_vitest_report(report) == 22


def test_json_document_skips_a_log_line_that_starts_with_a_bracket() -> None:
    text = "[vite] warn: something\n" + json.dumps({"numTotalTests": 3}) + "\n"
    assert count_tests.count_vitest_report(count_tests._json_document(text)) == 3


def _layer() -> count_tests.Layer:
    return count_tests.Layer("Web unit", "Stores and logic", "Vitest", 333)


def test_check_returns_1_when_the_table_is_stale(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    readme = tmp_path / "README.md"
    readme.write_text(f"{count_tests.START}\n| old |\n{count_tests.END}\n", encoding="utf-8")
    monkeypatch.setattr(count_tests, "README", readme)
    monkeypatch.setattr(count_tests, "collect", lambda: [_layer()])
    assert count_tests.main(["--check"]) == 1
    captured = capsys.readouterr()
    assert "stale" in captured.err
    assert "Traceback" not in captured.err


def test_check_returns_0_when_the_table_matches(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    readme = tmp_path / "README.md"
    table = count_tests.render_table([_layer()])
    readme.write_text(count_tests.marked_block(table) + "\n", encoding="utf-8")
    monkeypatch.setattr(count_tests, "README", readme)
    monkeypatch.setattr(count_tests, "collect", lambda: [_layer()])
    assert count_tests.main(["--check"]) == 0


def test_write_changes_only_the_marked_block(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    readme = tmp_path / "README.md"
    readme.write_text(
        f"Intro\n{count_tests.START}\n| old |\n{count_tests.END}\nAfter\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(count_tests, "README", readme)
    monkeypatch.setattr(count_tests, "collect", lambda: [_layer()])
    assert count_tests.main(["--write"]) == 0
    text = readme.read_text(encoding="utf-8")
    assert text.startswith("Intro\n")
    assert text.endswith("\nAfter\n")
    assert "| old |" not in text
    assert "| 333 |" in text


def test_missing_markers_exit_2_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    readme = tmp_path / "README.md"
    readme.write_text("# Skyhaul\n", encoding="utf-8")
    monkeypatch.setattr(count_tests, "README", readme)
    monkeypatch.setattr(count_tests, "collect", lambda: [_layer()])
    assert count_tests.main(["--check"]) == 2
    assert count_tests.main(["--write"]) == 2
    captured = capsys.readouterr()
    assert "missing the test-counts markers" in captured.err
    assert "Traceback" not in captured.err


def test_run_appends_the_last_stderr_line(monkeypatch: pytest.MonkeyPatch) -> None:
    class Done:
        returncode = 1
        stdout = ""
        stderr = "first\nbrowser missing\n"

    monkeypatch.setattr(count_tests.subprocess, "run", lambda *args, **kwargs: Done())
    with pytest.raises(count_tests.CountError, match="browser missing"):
        count_tests._run(("pnpm", "exec", "vitest"), Path("."))


def test_run_uses_stdout_when_stderr_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    class Done:
        returncode = 1
        stdout = "FAIL ChatPanel\nAssertionError: Target cannot be null\n"
        stderr = ""

    monkeypatch.setattr(count_tests.subprocess, "run", lambda *args, **kwargs: Done())
    with pytest.raises(count_tests.CountError, match="Target cannot be null"):
        count_tests._run(("pnpm", "exec", "vitest"), Path("."))


def test_collect_suite_names_the_suite_when_the_command_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(command: tuple[str, ...], cwd: Path) -> str:
        raise count_tests.CountError("pnpm exited 1 while counting: browser missing")

    monkeypatch.setattr(count_tests, "_run", fail)
    suite = next(item for item in count_tests.SUITES if item.name == "Web unit")
    with pytest.raises(count_tests.CountError, match="Web unit: pnpm exited 1"):
        count_tests.collect_suite(suite)


def test_collect_suite_rejects_an_empty_pytest_report(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(count_tests, "_run", lambda command, cwd: "")
    with pytest.raises(count_tests.CountError, match="did not report"):
        count_tests.collect_suite(count_tests.SUITES[0])


def test_collect_suite_rejects_zero_pytest_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(count_tests, "_run", lambda command, cwd: "0 tests collected in 0.01s\n")
    with pytest.raises(count_tests.CountError, match="collected no tests"):
        count_tests.collect_suite(count_tests.SUITES[0])


def test_collect_suite_rejects_a_zero_vitest_report(monkeypatch: pytest.MonkeyPatch) -> None:
    def write_zero(command: tuple[str, ...], cwd: Path) -> str:
        Path(command[-1]).write_text('{"numTotalTests": 0}\n', encoding="utf-8")
        return ""

    monkeypatch.setattr(count_tests, "_run", write_zero)
    suite = next(item for item in count_tests.SUITES if item.name == "Web unit")
    with pytest.raises(count_tests.CountError, match="collected no tests"):
        count_tests.collect_suite(suite)
