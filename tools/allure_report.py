"""The Allure command line tool, pinned by checksum, and the HTML report it makes.

    allure_report.py install DEST
        download the pinned release, verify its SHA-256 and unpack it into DEST
    allure_report.py report --cli DEST --results DIR --out DIR [--history DIR]
        [--reference DIR]
        make the report of a run's results. --history is the history folder of an earlier
        report. --reference also gets a report made from no results at all: the tool's own
        files, which the upload gate (tools/upload_gate.py) compares byte for byte.

The tool needs Java. It reads results that no gate has checked yet, and an error message may
quote them, so what it prints is shown only through tools/safe_output.py. It runs without
this process's environment.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from tools.e2e_stack import Stack, StackError
from tools.safe_output import print_checked

VERSION: Final = "2.46.2"
SHA256: Final = "43da085ce226c239c886d2818e4eec7be2a9a09ac0f3f42a6b092cdb27be696e"
URL: Final = (
    f"https://github.com/allure-framework/allure2/releases/download/{VERSION}/allure-{VERSION}.zip"
)
DOWNLOAD_TIMEOUT_S: Final = 120
REPORT_TIMEOUT_S: Final = 300
ENVIRONMENT: Final = ("PATH", "HOME", "TMPDIR", "JAVA_HOME")


class ReportError(Exception):
    """Never holds a value from the results."""


def executable(cli: Path) -> Path:
    return cli / f"allure-{VERSION}" / "bin" / "allure"


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_S) as answer:  # noqa: S310
        data: bytes = answer.read()
    return data


def install(dest: Path, fetch: Callable[[str], bytes] = _download) -> None:
    """Nothing is written unless the download has the pinned checksum."""
    data = fetch(URL)
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ReportError(f"allure-{VERSION}.zip does not have the pinned checksum")
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as release:
        release.extractall(dest)
    executable(dest).chmod(0o755)


def _generate(cli: Path, results: Path, out: Path) -> None:
    command = [str(executable(cli)), "generate", str(results), "--clean", "-o", str(out)]
    env = {name: os.environ[name] for name in ENVIRONMENT if name in os.environ}
    done = subprocess.run(  # noqa: S603 - the verified tool and paths of our own
        command,
        env=env,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=REPORT_TIMEOUT_S,
        check=False,
    )
    if output := f"{done.stdout}{done.stderr}".strip():
        try:
            print_checked(output, Stack().secret_values())
        except StackError:
            print("Output of allure withheld: the stack's secrets are not known.")
    if done.returncode != 0:
        raise ReportError(f"allure generate failed with exit code {done.returncode}")


def report(
    cli: Path,
    results: Path,
    out: Path,
    history: Path | None = None,
    reference: Path | None = None,
    generate: Callable[[Path, Path, Path], None] = _generate,
) -> bool:
    """True if there was something to report. An earlier report is removed either way."""
    shutil.rmtree(out, ignore_errors=True)
    if reference is not None:
        shutil.rmtree(reference, ignore_errors=True)
    if not results.is_dir() or not any(results.iterdir()):
        print(f"allure-report: no results in {results}: no report")
        return False
    with tempfile.TemporaryDirectory(prefix="allure-report-") as folder:
        # A copy: the history goes into the input, and the run's results stay as they are.
        staged = Path(folder) / "results"
        shutil.copytree(results, staged, symlinks=True)
        if history is not None and history.is_dir():
            (staged / "history").mkdir(exist_ok=True)
            for file in history.glob("*.json"):
                if file.is_file() and not file.is_symlink():
                    shutil.copyfile(file, staged / "history" / file.name)
        generate(cli, staged, out)
        if reference is not None:
            empty = Path(folder) / "no-results"
            empty.mkdir()
            generate(cli, empty, reference)
    print(f"allure-report: the report is in {out}")
    return True


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="allure_report")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("install").add_argument("dest", type=Path)
    making = actions.add_parser("report")
    for name in ("--cli", "--results", "--out"):
        making.add_argument(name, type=Path, required=True)
    making.add_argument("--history", type=Path)
    making.add_argument("--reference", type=Path)
    options = parser.parse_args(argv)
    try:
        if options.action == "install":
            install(options.dest)
        else:
            report(options.cli, options.results, options.out, options.history, options.reference)
    except (ReportError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"allure-report: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
