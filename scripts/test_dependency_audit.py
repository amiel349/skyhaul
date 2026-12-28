"""The dependency audit's verdict: what fails, what is only reported, and an outage that is
neither a finding nor a pass. The JSON shapes are the ones pip-audit 2.10 and pnpm 12 write."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "dependency_audit", Path(__file__).with_name("dependency_audit.py")
)
assert _SPEC
assert _SPEC.loader
dependency_audit = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = dependency_audit
_SPEC.loader.exec_module(dependency_audit)

CLEAN_PIP: dict[str, Any] = {
    "dependencies": [{"name": "flask", "version": "3.1.3", "vulns": []}],
    "fixes": [],
}
VULNERABLE_PIP: dict[str, Any] = {
    "dependencies": [
        {
            "name": "jinja2",
            "version": "3.1.2",
            "vulns": [{"id": "GHSA-h5c8-rqwp-cp95", "fix_versions": ["3.1.3"], "aliases": []}],
        }
    ],
    "fixes": [],
}
SKIPPED_PIP: dict[str, Any] = {
    "dependencies": [{"name": "private-thing", "skip_reason": "not found on PyPI"}],
    "fixes": [],
}
EMPTY_PIP: dict[str, Any] = {"dependencies": [], "fixes": []}
CLEAN_PNPM: dict[str, Any] = {"advisories": {}, "metadata": {"vulnerabilities": {}}}
PNPM_ERROR: dict[str, Any] = {"error": {"code": "ERR_PNPM_AUDIT_BAD_RESPONSE"}}


def pnpm(severity: str, package: str = "ws") -> dict[str, Any]:
    advisory = {
        "id": 1,
        "github_advisory_id": f"GHSA-{package}",
        "module_name": package,
        "severity": severity,
        "patched_versions": ">=8.23.0",
        "findings": [{"version": "8.21.3", "paths": [f"socket.io-client>{package}"]}],
    }
    return {"advisories": {"1": advisory}, "metadata": {"vulnerabilities": {severity: 1}}}


MISSING = object()
"""No file at all: the tool crashed or could not reach its service."""


def write(tmp_path: Path, name: str, content: object) -> Path:
    path = tmp_path / f"{name}.json"
    if content is not MISSING:
        path.write_text(content if isinstance(content, str) else json.dumps(content))
    return path


@pytest.mark.parametrize(
    ("python_runtime", "python_all", "node_prod", "node_all", "expected"),
    [
        (CLEAN_PIP, CLEAN_PIP, CLEAN_PNPM, CLEAN_PNPM, 0),
        (VULNERABLE_PIP, VULNERABLE_PIP, CLEAN_PNPM, CLEAN_PNPM, 1),
        (CLEAN_PIP, CLEAN_PIP, pnpm("high"), pnpm("high"), 1),
        (CLEAN_PIP, CLEAN_PIP, pnpm("critical"), pnpm("critical"), 1),
        (CLEAN_PIP, CLEAN_PIP, pnpm("moderate"), pnpm("moderate"), 0),
        (CLEAN_PIP, VULNERABLE_PIP, CLEAN_PNPM, pnpm("high", "domutils"), 0),
        (MISSING, CLEAN_PIP, CLEAN_PNPM, CLEAN_PNPM, 2),
        ("<html>502 Bad Gateway</html>", CLEAN_PIP, CLEAN_PNPM, CLEAN_PNPM, 2),
        (SKIPPED_PIP, CLEAN_PIP, CLEAN_PNPM, CLEAN_PNPM, 2),
        (EMPTY_PIP, CLEAN_PIP, CLEAN_PNPM, CLEAN_PNPM, 2),
        (CLEAN_PIP, CLEAN_PIP, PNPM_ERROR, CLEAN_PNPM, 2),
        (CLEAN_PIP, CLEAN_PIP, "", CLEAN_PNPM, 2),
        (VULNERABLE_PIP, VULNERABLE_PIP, PNPM_ERROR, CLEAN_PNPM, 1),
        (CLEAN_PIP, MISSING, CLEAN_PNPM, PNPM_ERROR, 0),
    ],
    ids=[
        "clean",
        "python-runtime-vulnerable",
        "web-production-high",
        "web-production-critical",
        "web-production-moderate-is-reported",
        "developer-only-is-reported",
        "python-report-missing",
        "python-report-not-json",
        "python-package-skipped",
        "python-report-lists-no-package",
        "pnpm-registry-error",
        "pnpm-empty-output",
        "a-known-vulnerability-wins-over-an-outage",
        "developer-outage-is-reported",
    ],
)
def test_the_exit_code_says_vulnerable_could_not_check_or_nothing_to_fix(
    tmp_path: Path,
    python_runtime: object,
    python_all: object,
    node_prod: object,
    node_all: object,
    expected: int,
) -> None:
    argv = [
        "--python-runtime", str(write(tmp_path, "python-runtime", python_runtime)),
        "--python-all", str(write(tmp_path, "python-all", python_all)),
        "--node-prod", str(write(tmp_path, "node-prod", node_prod)),
        "--node-all", str(write(tmp_path, "node-all", node_all)),
    ]  # fmt: skip

    assert dependency_audit.main(argv) == expected


def test_an_outage_reads_as_could_not_check_in_the_summary_never_as_a_pass(
    tmp_path: Path,
) -> None:
    summary = tmp_path / "summary.md"
    argv = [
        "--python-runtime", str(write(tmp_path, "python-runtime", MISSING)),
        "--python-all", str(write(tmp_path, "python-all", VULNERABLE_PIP)),
        "--node-prod", str(write(tmp_path, "node-prod", CLEAN_PNPM)),
        "--node-all", str(write(tmp_path, "node-all", CLEAN_PNPM)),
        "--summary", str(summary),
    ]  # fmt: skip

    dependency_audit.main(argv)

    text = summary.read_text()
    assert "**Could not check** what we ship. This is not a pass." in text
    assert "No known vulnerability" not in text
    assert "| jinja2 | 3.1.2 | GHSA-h5c8-rqwp-cp95 | - | 3.1.3 |" in text  # developer-only


def test_a_shipped_advisory_is_not_listed_as_developer_only_when_dev_adds_a_version(
    tmp_path: Path,
) -> None:
    summary = tmp_path / "summary.md"
    full = pnpm("high")
    full["advisories"]["1"]["findings"].append({"version": "8.22.0", "paths": ["vitest>ws"]})
    argv = [
        "--python-runtime", str(write(tmp_path, "python-runtime", CLEAN_PIP)),
        "--python-all", str(write(tmp_path, "python-all", CLEAN_PIP)),
        "--node-prod", str(write(tmp_path, "node-prod", pnpm("high"))),
        "--node-all", str(write(tmp_path, "node-all", full)),
        "--summary", str(summary),
    ]  # fmt: skip

    assert dependency_audit.main(argv) == 1
    assert "developer only" not in summary.read_text()
