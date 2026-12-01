"""The last gate before CI uploads anything of an E2E run. Nothing unscrubbed is uploaded.

    uv run --group e2e python -m tools.upload_gate --staging DIR [--approvals DIR]...
        [--reference DIR] NAME=PATH...

It builds a new staging folder: each source PATH (a file or a folder, skipped if absent)
becomes DIR/NAME. Every file is checked, and the staging folder appears only if every file of
every source passed. CI uploads from it alone, and only after this step succeeded. What
cannot be shown to be clean refuses the whole upload:

- **Text** (by its suffix) must be UTF-8 without NUL bytes, and pass the framework's leak
  check, which knows every generated secret of this stack (.env.e2e) besides the shapes of
  credentials.
- **A screenshot, a video or a trace** must be, byte for byte, one the run approved. The
  framework records the SHA-256 of each binary that passed its own publishing rules (a trace
  that was scrubbed and then verified; a picture of a tab that no password was typed into)
  in the ``--approvals`` folder (artifacts/publishing.py). Its bytes must also be of the kind
  its suffix says and pass the leak check. A trace is opened: every member must be a known
  picture or font, or text, and each passes the leak check.
- **An asset of the report tool** (fonts, icons, scripts) must be, byte for byte, a file of
  the report that the same verified tool made from no results at all (``--reference``,
  tools/allure_report.py). Such a file cannot hold anything of this run; it is still searched
  for the stack's secrets.
- A symlink or other special file, an unknown kind, an unreadable or damaged file fails.

Last, gitleaks scans every text that passed, the members of the traces included, and the
printable parts of every approved binary. It does not unpack what is compressed inside one.

The output names files and rules only, never what was found.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

from tests.infra.artifacts.allure_redaction import WITHHELD
from tests.infra.artifacts.leak_check import LeakCheck
from tests.infra.artifacts.redaction import Redactor
from tests.infra.artifacts.trace_scrubber import BINARY_KINDS
from tools.e2e_stack import Stack, StackError

TEXT_SUFFIXES: Final = frozenset(
    {".css", ".csv", ".html", ".js", ".json", ".properties", ".svg", ".txt", ".xml"}
)
PICTURE_KINDS: Final = {".png": b"\x89PNG\r\n\x1a\n", ".webm": b"\x1a\x45\xdf\xa3"}
APPROVED_SUFFIXES: Final = frozenset({*PICTURE_KINDS, ".zip"})
PRINTABLE_RUN: Final = re.compile(rb"[\x20-\x7e\t\r\n]{8,}")
HIDDEN_NAME: Final = "<a path that holds a secret>"
GITLEAKS_ENVIRONMENT: Final = ("PATH", "HOME", "TMPDIR")
LEAKS_FOUND: Final = 3
"""The exit code gitleaks is told to use for findings, so that no error of its own looks
like them."""


@dataclass(frozen=True)
class Problem:
    file: str
    rule: str

    def __str__(self) -> str:
        return f"{self.file}: {self.rule}"


Scanner = Callable[[Path], list[tuple[str, str]]]
"""Scans a folder of files and returns (file name, rule) for each finding. Raises
``GateError`` when it could not scan."""


class GateError(Exception):
    """The gate could not do its job, so nothing may be uploaded. Never holds a value."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def approved_digests(folders: Sequence[Path]) -> frozenset[str]:
    return frozenset(
        line.strip()
        for folder in folders
        for record in folder.glob("*.sha256")
        for line in record.read_text().splitlines()
    )


def reference_digests(folder: Path | None) -> frozenset[str]:
    if folder is None or not folder.is_dir():
        return frozenset()
    return frozenset(sha256(p.read_bytes()) for p in folder.rglob("*") if p.is_file())


class _Scratch:
    """What gitleaks scans: copies under names of the gate's own, so that no name from the
    run can match one of gitleaks' path rules or plant its configuration."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.labels: dict[str, str] = {}

    def add(self, label: str, suffix: str, data: bytes) -> None:
        suffix = suffix if suffix in TEXT_SUFFIXES else ".txt"
        name = f"file-{len(self.labels):06d}{suffix}"
        (self.folder / name).write_bytes(data)
        self.labels[name] = label

    def add_printable(self, label: str, data: bytes) -> None:
        """The readable parts of a binary: gitleaks cannot be given the bytes as they are."""
        if runs := PRINTABLE_RUN.findall(data):
            self.add(label, ".txt", b"\n".join(runs))


class UploadGate:
    def __init__(
        self,
        secrets: Sequence[str],
        approved: frozenset[str],
        reference: frozenset[str],
        scanner: Scanner,
    ) -> None:
        if not secrets:
            raise GateError("no secret of the stack is known, so none could be looked for")
        self._redactor = Redactor()
        self._redactor.register(*secrets)
        self._leak_check = LeakCheck(self._redactor)
        self._approved = approved
        self._reference = reference
        self._scanner = scanner

    def build(self, staging: Path, sources: Sequence[tuple[str, Path]]) -> list[Problem]:
        """Fill a new ``staging`` folder from ``sources``. Returns the problems. With any, or
        on any error, no staging folder is left."""
        _remove(staging)
        staging.parent.mkdir(parents=True, exist_ok=True)
        building = Path(tempfile.mkdtemp(prefix=".staging-", dir=staging.parent))
        try:
            with tempfile.TemporaryDirectory(prefix="upload-gate-") as folder:
                scratch = _Scratch(Path(folder))
                problems: list[Problem] = []
                for name, source in sources:
                    problems += self._take(name, source, building / name, scratch)
                if scratch.labels:
                    problems += [
                        Problem(scratch.labels.get(file, "<unknown file>"), f"gitleaks: {rule}")
                        for file, rule in self._scanner(scratch.folder)
                    ]
            if not problems:
                building.rename(staging)
            return problems
        finally:
            _remove(building)

    def _take(self, name: str, source: Path, target: Path, scratch: _Scratch) -> Iterator[Problem]:
        if not source.is_symlink() and not source.exists():
            print(f"upload-gate: nothing at {name}: skipped")
            return
        for path, relative in _entries(source):
            label = self._label(str(PurePosixPath(name, relative)))
            if label == HIDDEN_NAME:
                yield Problem(label, "the name of a file or folder holds a secret")
                continue
            try:
                mode = path.lstat().st_mode
                if stat.S_ISDIR(mode):
                    continue
                if not stat.S_ISREG(mode):
                    yield Problem(label, "a symlink or another special file")
                    continue
                data = path.read_bytes()
            except OSError:
                yield Problem(label, "unreadable")
                continue
            # A source that is one file keeps its own name inside the folder of its NAME.
            inside = relative if relative.parts else PurePosixPath(source.name)
            suffix = inside.suffix.lower()
            if problems := list(self._rules_broken(label, suffix, data, scratch)):
                yield from problems
                continue
            # These very bytes were checked: the source is not read again.
            destination = target / inside
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)

    def _label(self, path: str) -> str:
        return HIDDEN_NAME if self._leak_check.problem_in(path.encode(errors="replace")) else path

    def _rules_broken(
        self, label: str, suffix: str, data: bytes, scratch: _Scratch
    ) -> Iterator[Problem]:
        if sha256(data) in self._reference:
            if any(literal.encode() in data for literal in self._redactor.literals):
                yield Problem(label, "holds a registered secret")
            return
        if suffix not in TEXT_SUFFIXES | APPROVED_SUFFIXES:
            yield Problem(label, "a file of an unknown kind")
            return
        if data == WITHHELD:  # what the report's writer puts in place of a binary
            return
        if suffix in TEXT_SUFFIXES:
            if not _is_text(data):
                yield Problem(label, "not the text that its name says")
                return
        else:
            if suffix in PICTURE_KINDS and not data.startswith(PICTURE_KINDS[suffix]):
                yield Problem(label, "not the picture or video that its name says")
                return
            if sha256(data) not in self._approved:
                yield Problem(label, "a binary that the run did not approve")
                return
        if found := self._leak_check.problem_in(data):
            yield Problem(label, f"holds {found}")
            return
        if suffix == ".zip":
            yield from self._zip_rules(label, data, scratch)
        elif suffix in TEXT_SUFFIXES:
            scratch.add(label, suffix, data)
        else:
            scratch.add_printable(label, data)

    def _zip_rules(self, label: str, data: bytes, scratch: _Scratch) -> Iterator[Problem]:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                members = archive.infolist()
                if len({m.filename for m in members}) != len(members):
                    yield Problem(label, "a zip with two members of one name")
                    return
                # Reading checks each member's CRC; an encrypted one cannot be read.
                contents = [(m.filename, archive.read(m)) for m in members]
        except Exception:  # damaged, encrypted, an unknown compression: not guessed at
            yield Problem(label, "a damaged zip, or one that cannot be read")
            return
        for number, (name, content) in enumerate(contents):
            if self._leak_check.problem_in(name.encode(errors="replace")):
                yield Problem(f"{label}!member {number}", "the name of a member holds a secret")
                continue
            member = f"{label}!{name}"
            if found := self._leak_check.problem_in(content):
                yield Problem(member, f"holds {found}")
            elif content.startswith(BINARY_KINDS):
                scratch.add_printable(member, content)
            else:
                if _is_text(content):
                    scratch.add(member, PurePosixPath(name).suffix.lower(), content)
                else:
                    yield Problem(member, "a member of an unknown binary kind")


def _entries(source: Path) -> Iterator[tuple[Path, PurePosixPath]]:
    """The source itself, or everything below it, with paths relative to it. Symlinks are
    returned as entries, never followed."""
    if source.is_symlink() or not source.is_dir():
        yield source, PurePosixPath()
        return

    def unlisted(error: OSError) -> None:
        raise GateError("a folder of a source could not be listed")

    for folder, folders, files in os.walk(source, onerror=unlisted, followlinks=False):
        folders.sort()
        for name in sorted([*folders, *files]):
            path = Path(folder, name)
            yield path, PurePosixPath(path.relative_to(source).as_posix())


def _is_text(data: bytes) -> bool:
    if b"\0" in data:
        return False
    try:
        data.decode()
    except UnicodeDecodeError:
        return False
    return True


def _remove(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def gitleaks(executable: str) -> Scanner:
    def scan(folder: Path) -> list[tuple[str, str]]:
        with tempfile.TemporaryDirectory(prefix="upload-gate-report-") as out:
            report = Path(out) / "report.json"
            command = [
                executable,
                "dir",
                str(folder),
                "--no-banner",
                "--redact",
                # A comment in a file must not switch a rule off.
                "--ignore-gitleaks-allow",
                "--report-format=json",
                f"--report-path={report}",
                f"--exit-code={LEAKS_FOUND}",
                "--log-level=error",
            ]
            # No GITLEAKS_CONFIG or anything else of the caller's can change the rules.
            env = {n: os.environ[n] for n in GITLEAKS_ENVIRONMENT if n in os.environ}
            try:
                done = subprocess.run(  # noqa: S603 - arguments of our own
                    command, env=env, capture_output=True, check=False
                )
                if done.returncode == 0:
                    return []
                if done.returncode != LEAKS_FOUND:
                    raise GateError(f"gitleaks failed with exit code {done.returncode}")
                findings = json.loads(report.read_text())
                found = [(Path(f["File"]).name, str(f["RuleID"])) for f in findings]
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise GateError(f"gitleaks could not be run: {type(exc).__name__}") from None
            if not found:
                raise GateError("gitleaks reported a leak and named none")
            return found

    return scan


def _source(argument: str) -> tuple[str, Path]:
    name, separator, path = argument.partition("=")
    if not separator or not path or not name.replace("-", "").isalnum():
        raise argparse.ArgumentTypeError(f"not NAME=PATH: {argument!r}")
    return name, Path(path)


def main(argv: Sequence[str], stack: Stack | None = None) -> int:
    parser = argparse.ArgumentParser(prog="upload_gate")
    parser.add_argument("--staging", type=Path, required=True)
    parser.add_argument("--approvals", type=Path, action="append", default=[])
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--gitleaks", default="gitleaks")
    parser.add_argument("sources", type=_source, nargs="+", metavar="NAME=PATH")
    options = parser.parse_args(argv)
    try:
        # Whatever happens next, an earlier run's staging folder must not survive it.
        _remove(options.staging)
        gate = UploadGate(
            (stack or Stack()).secret_values(),
            approved_digests(options.approvals),
            reference_digests(options.reference),
            gitleaks(options.gitleaks),
        )
        problems = gate.build(options.staging, options.sources)
    except (GateError, StackError) as exc:
        print(f"upload-gate: REFUSED, nothing is staged: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        # The type only: a message or a traceback could quote what was being checked.
        print(f"upload-gate: REFUSED, nothing is staged: {type(exc).__name__}", file=sys.stderr)
        return 1
    if problems:
        for problem in problems:
            print(f"upload-gate: {problem}", file=sys.stderr)
        print(
            f"upload-gate: REFUSED, nothing is staged ({len(problems)} problem(s))",
            file=sys.stderr,
        )
        return 1
    files = sum(p.is_file() for p in options.staging.rglob("*"))
    print(f"upload-gate: passed, {files} file(s) staged in {options.staging}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
