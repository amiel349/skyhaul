"""Judge the dependency audit (``.github/workflows/dependency-audit.yml``) from the tools' JSON.

Four reports, each a file the workflow wrote:

- ``--python-runtime``: pip-audit over the locked runtime dependencies of the Python services;
- ``--python-all``: pip-audit over every locked Python dependency, the developer ones too;
- ``--node-prod``: ``pnpm audit --prod --json`` (what the web build ships);
- ``--node-all``: ``pnpm audit --json``, the developer dependencies too.

A known vulnerability in what we ship fails: any pip-audit finding in the runtime set, and a
high or critical advisory in the production web dependencies. Developer-only findings, and
moderate or low ones in production, go to the summary and never fail.

The tools' exit codes are not used: both exit 1 for a finding and for a request that failed.
A report that is missing, is not the JSON the tool writes, lists no package or skipped one is
"could not check": it is never read as a finding and never as a pass.

Exit codes: 0 nothing to fix in what we ship, 1 a vulnerability there, 2 could not check.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FAILING_NODE_SEVERITIES = frozenset({"high", "critical"})
OK, VULNERABLE, UNCHECKED = 0, 1, 2


@dataclass(frozen=True)
class Finding:
    package: str
    version: str
    advisory: str
    severity: str
    fix: str


@dataclass(frozen=True)
class Report:
    """One tool's answer: its findings, or why it could not be read (``problem``)."""

    findings: tuple[Finding, ...] = ()
    problem: str = ""


def _load(path: Path) -> Any:
    """The parsed file, or None when it is missing or not JSON (the tool failed)."""
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def read_pip_audit(path: Path) -> Report:
    data = _load(path)
    if not isinstance(data, dict) or not isinstance(data.get("dependencies"), list):
        return Report(problem=f"{path.name}: no pip-audit report (PyPI or OSV unreachable?)")
    if not data["dependencies"]:
        # We always ship dependencies: none means the export or the tool went wrong.
        return Report(problem=f"{path.name}: pip-audit checked no package")
    findings: list[Finding] = []
    skipped: list[str] = []
    for dependency in data["dependencies"]:
        if "skip_reason" in dependency:
            skipped.append(str(dependency.get("name")))
            continue
        for vuln in dependency.get("vulns", []):
            findings.append(
                Finding(
                    package=str(dependency["name"]),
                    version=str(dependency["version"]),
                    advisory=str(vuln["id"]),
                    severity="",
                    fix=", ".join(vuln.get("fix_versions") or []) or "none",
                )
            )
    problem = f"{path.name}: not checked: {', '.join(skipped)}" if skipped else ""
    return Report(findings=tuple(findings), problem=problem)


def read_pnpm_audit(path: Path) -> Report:
    data = _load(path)
    if (
        not isinstance(data, dict)
        or "error" in data
        or not isinstance(data.get("advisories"), dict)
        or not isinstance(data.get("metadata"), dict)
    ):
        return Report(problem=f"{path.name}: no pnpm audit report (registry unreachable?)")
    findings = [
        Finding(
            package=str(advisory["module_name"]),
            version=", ".join(sorted({f["version"] for f in advisory.get("findings", [])})),
            advisory=str(advisory.get("github_advisory_id") or advisory.get("id")),
            severity=str(advisory["severity"]),
            fix=str(advisory.get("patched_versions") or "none"),
        )
        for advisory in data["advisories"].values()
    ]
    return Report(findings=tuple(findings))


def _table(title: str, findings: list[Finding]) -> list[str]:
    if not findings:
        return []
    lines = [f"#### {title}", "", "| Package | Version | Advisory | Severity | Fixed in |"]
    lines.append("|---|---|---|---|---|")
    for f in sorted(findings, key=lambda f: (f.package, f.advisory)):
        lines.append(
            f"| {f.package} | {f.version} | {f.advisory} | {f.severity or '-'} | {f.fix} |"
        )
    return [*lines, ""]


def _not_in(everything: tuple[Finding, ...], shipped: tuple[Finding, ...]) -> list[Finding]:
    keys = {(f.package, f.advisory) for f in shipped}
    return [f for f in everything if (f.package, f.advisory) not in keys]


def judge(
    python_runtime: Report, python_all: Report, node_prod: Report, node_all: Report
) -> tuple[int, str]:
    """The exit code and the markdown summary."""
    shipped_python = list(python_runtime.findings)
    shipped_node = [f for f in node_prod.findings if f.severity in FAILING_NODE_SEVERITIES]
    node_prod_minor = [f for f in node_prod.findings if f.severity not in FAILING_NODE_SEVERITIES]
    # By (package, advisory): pnpm joins every version an advisory was found at, so the full
    # report can name more versions than --prod for a package that ships.
    dev_python = _not_in(python_all.findings, python_runtime.findings)
    dev_node = _not_in(node_all.findings, node_prod.findings)

    shipped_problems = [r.problem for r in (python_runtime, node_prod) if r.problem]
    dev_problems = [r.problem for r in (python_all, node_all) if r.problem]

    if shipped_python or shipped_node:
        code, verdict = VULNERABLE, "**Vulnerable:** a known vulnerability in what we ship."
    elif shipped_problems:
        code, verdict = UNCHECKED, "**Could not check** what we ship. This is not a pass."
    else:
        code, verdict = OK, "**No known vulnerability** in what we ship."

    lines = ["### Dependency audit", "", verdict, ""]
    for problem in shipped_problems:
        lines.append(f"- Could not check: {problem}")
    if shipped_problems:
        lines.append("")
    lines += _table("Python runtime (fails)", shipped_python)
    lines += _table("Web production, high or critical (fails)", shipped_node)
    lines += _table("Web production, moderate or low (reported)", node_prod_minor)
    lines += _table("Python, developer only (reported)", dev_python)
    lines += _table("Web, developer only (reported)", dev_node)
    for problem in dev_problems:
        lines.append(f"- Developer dependencies, could not check: {problem}")
    return code, "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("python-runtime", "python-all", "node-prod", "node-all"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument(
        "--summary", type=Path, help="append the summary here ($GITHUB_STEP_SUMMARY)"
    )
    args = parser.parse_args(argv)

    code, summary = judge(
        read_pip_audit(args.python_runtime),
        read_pip_audit(args.python_all),
        read_pnpm_audit(args.node_prod),
        read_pnpm_audit(args.node_all),
    )
    print(summary)
    if args.summary:
        with args.summary.open("a") as out:
            out.write(summary)
    if code == VULNERABLE:
        print("::error title=Vulnerable dependency::A shipped dependency has a known vulnerability")
    elif code == UNCHECKED:
        print("::error title=Could not check::An audit service did not answer; this is no pass")
    return code


if __name__ == "__main__":
    sys.exit(main())
