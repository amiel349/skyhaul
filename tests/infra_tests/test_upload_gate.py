"""The upload gate: what it stages, and that each planted leak makes it stage nothing. The
real gitleaks runs here."""

from __future__ import annotations

import base64
import hashlib
import secrets
import string
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.infra.artifacts.allure_redaction import WITHHELD
from tests.infra.artifacts.publishing import ApprovedBinaries, TestArtifacts
from tests.infra.artifacts.redaction import Redactor
from tools import upload_gate

PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256))


def _canary(kind: str) -> str:
    return "".join(["Canary", kind, "Zt41hRw6"])


SECRET = _canary("Gate")
"""Stands for a generated secret of the stack."""


def _github_token() -> str:
    """Made up on each run. Only gitleaks knows its shape: the leak check does not."""
    letters = string.ascii_letters + string.digits
    return "ghp_" + "".join(secrets.choice(letters) for _ in range(36))


class FakeStack:
    def secret_values(self) -> tuple[str, ...]:
        return (SECRET,)


class Run:
    """A run's outputs, with one trace and one screenshot that the framework approved."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.failures = root / "failures"
        self.report = root / "report"
        self.reference = root / "reference"
        self.approvals = root / "approvals"
        self.staging = root / "upload"
        for folder in (self.failures, self.report, self.reference):
            folder.mkdir()
        self.approved = ApprovedBinaries(self.approvals)
        self.picture("screenshot.png", PNG)
        self.trace("trace.zip", {"trace.trace": b'{"type": "log"}\n', "resources/a.png": PNG})
        (self.failures / "log.txt").write_text("a clean log\n")
        (self.failures / "withheld.png").write_bytes(WITHHELD)
        for folder in (self.report, self.reference):
            # A font of the tool: binary, of a kind no run may add.
            (folder / "font.woff2").write_bytes(b"wOF2\x00\x01\x02")

    def picture(self, name: str, data: bytes, *, approve: bool = True) -> None:
        (self.failures / name).write_bytes(data)
        if approve:
            self.approved.approve(data)

    def trace(self, name: str, members: dict[str, bytes], *, approve: bool = True) -> None:
        path = self.failures / name
        # Compressed, as a real trace is: only reading a member shows what is in it.
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for member, data in members.items():
                archive.writestr(member, data)
        if approve:
            self.approved.approve(path.read_bytes())

    def gate(self, *extra: str) -> int:
        arguments = [
            f"--staging={self.staging}",
            f"--approvals={self.approvals}",
            f"--reference={self.reference}",
            *extra,
            f"failures={self.failures}",
            f"report={self.report}",
            f"results={self.root / 'absent.json'}",
        ]
        return upload_gate.main(arguments, stack=FakeStack())  # type: ignore[arg-type]


@pytest.fixture
def run(tmp_path: Path) -> Run:
    return Run(tmp_path)


def test_clean_outputs_are_staged_byte_for_byte(run: Run) -> None:
    assert run.gate() == 0

    staged = {
        str(p.relative_to(run.staging)): p.read_bytes()
        for p in run.staging.rglob("*")
        if p.is_file()
    }
    assert sorted(staged) == [
        "failures/log.txt",
        "failures/screenshot.png",
        "failures/trace.zip",
        "failures/withheld.png",
        "report/font.woff2",
    ]
    assert staged["failures/trace.zip"] == (run.failures / "trace.zip").read_bytes()


def _text(content: str) -> Callable[[Run], str]:
    def plant(run: Run) -> str:
        (run.failures / "log.txt").write_text(content)
        return content

    return plant


def _in_trace(run: Run) -> str:
    # Approved bytes: only reading the member can find it.
    run.trace("trace.zip", {"trace.trace": f"value {SECRET}\n".encode()})
    return SECRET


def _in_trace_for_gitleaks(run: Run) -> str:
    token = _github_token()
    run.trace("trace.zip", {"resources/app.js": f'const github_token = "{token}";\n'.encode()})
    return token


def _for_gitleaks(run: Run) -> str:
    token = _github_token()
    (run.report / "data.json").write_text(f'{{"note": "github_token={token}"}}')
    return token


def _with_allow_comment(run: Run) -> str:
    token = _github_token()
    (run.failures / "log.txt").write_text(f'github_token = "{token}" # gitleaks:allow\n')
    return token


def _damaged_zip(run: Run) -> str:
    data = b"PK\x03\x04 not really a zip"
    (run.failures / "trace.zip").write_bytes(data)
    run.approved.approve(data)
    return SECRET


def _file_name(run: Run) -> str:
    (run.failures / f"{SECRET}.txt").write_text("clean\n")
    return SECRET


def _link(run: Run) -> str:
    (run.failures / "link.txt").symlink_to(run.failures / "log.txt")
    return SECRET


def _linked_folder(run: Run) -> str:
    (run.failures / "linked").symlink_to(run.reference, target_is_directory=True)
    return SECRET


def _then(action: Callable[[Run], object]) -> Callable[[Run], str]:
    def plant(run: Run) -> str:
        action(run)
        return SECRET

    return plant


LEAKS: dict[str, tuple[Callable[[Run], str], str]] = {
    "secret-in-text": (_text(f"x {SECRET} y"), "holds a registered secret"),
    "secret-in-base64": (
        _text(base64.b64encode(f"login {SECRET} ".encode()).decode()),
        "holds a registered secret",
    ),
    "secret-in-an-approved-trace": (_in_trace, "trace.zip!trace.trace: holds a registered"),
    "gitleaks-only-secret-in-the-report": (_for_gitleaks, "data.json: gitleaks:"),
    "gitleaks-only-secret-in-a-trace": (_in_trace_for_gitleaks, "resources/app.js: gitleaks:"),
    "gitleaks-allow-comment": (_with_allow_comment, "log.txt: gitleaks:"),
    "secret-in-a-file-name": (_file_name, "the name of a file or folder holds a secret"),
    "secret-in-a-tool-asset": (
        _then(
            lambda run: [
                (folder / "app.js").write_text(f"// {SECRET}")
                for folder in (run.report, run.reference)
            ]
        ),
        "app.js: holds a registered secret",
    ),
    "unapproved-screenshot": (
        _then(lambda run: run.picture("other.png", PNG + b"1", approve=False)),
        "a binary that the run did not approve",
    ),
    "unapproved-trace": (
        _then(lambda run: run.trace("other.zip", {"a.trace": b"x"}, approve=False)),
        "a binary that the run did not approve",
    ),
    "picture-that-is-not-one": (
        _then(lambda run: run.picture("fake.png", b"plain text")),
        "not the picture or video that its name says",
    ),
    "binary-named-as-text": (
        _then(lambda run: (run.failures / "x.txt").write_bytes(b"\xff\x00")),
        "not the text that its name says",
    ),
    "unknown-kind": (
        _then(lambda run: (run.failures / ".env").write_text("A=1")),
        "a file of an unknown kind",
    ),
    "unknown-binary-in-a-trace": (
        _then(lambda run: run.trace("trace.zip", {"resources/x.dat": b"\x00\x01"})),
        "a member of an unknown binary kind",
    ),
    "nested-zip": (
        _then(lambda run: run.trace("trace.zip", {"inner.zip": b"PK\x03\x04\x00\xff"})),
        "a member of an unknown binary kind",
    ),
    "damaged-zip": (_damaged_zip, "a damaged zip"),
    "symlink": (_link, "a symlink or another special file"),
    "symlinked-folder": (_linked_folder, "a symlink or another special file"),
    "unreadable": (
        _then(lambda run: (run.failures / "log.txt").chmod(0)),
        "unreadable",
    ),
}


@pytest.mark.parametrize("case", LEAKS)
def test_a_planted_leak_stages_nothing_and_is_not_echoed(
    run: Run, case: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run.gate() == 0  # clean before the leak, and a staging folder to be removed
    plant, rule = LEAKS[case]
    planted = plant(run)
    capsys.readouterr()

    code = run.gate()

    output = "".join(capsys.readouterr())
    assert (code, run.staging.exists()) == (1, False)
    assert rule in output
    assert SECRET not in output
    assert planted not in output
    assert not list(run.root.glob(".staging-*"))


@pytest.mark.parametrize("gitleaks", ["no-such-gitleaks", "false"])
def test_a_gate_that_cannot_run_gitleaks_stages_nothing(run: Run, gitleaks: str) -> None:
    assert run.gate(f"--gitleaks={gitleaks}") == 1
    assert not run.staging.exists()


def test_a_gate_that_knows_no_secret_of_the_stack_stages_nothing(tmp_path: Path) -> None:
    class NoSecrets:
        def secret_values(self) -> tuple[str, ...]:
            return ()

    arguments = [f"--staging={tmp_path / 'upload'}", f"x={tmp_path}"]

    assert upload_gate.main(arguments, stack=NoSecrets()) == 1  # type: ignore[arg-type]
    assert not (tmp_path / "upload").exists()


def test_the_gate_accepts_exactly_the_bytes_the_framework_published(tmp_path: Path) -> None:
    approved = ApprovedBinaries(tmp_path / "approvals")
    artifacts = TestArtifacts(Redactor(), approved, tmp_path / "kept", tmp_path, lambda *_: None)

    artifacts.picture("tab video", b"\x1a\x45\xdf\xa3 frames", "webm")

    kept = (tmp_path / "kept" / "tab-video.webm").read_bytes()
    digests = upload_gate.approved_digests([tmp_path / "approvals"])
    assert digests == {hashlib.sha256(kept).hexdigest()}


@pytest.mark.parametrize("place", ["a picture", "a picture inside a trace"])
def test_gitleaks_also_reads_the_text_inside_an_approved_binary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], place: str
) -> None:
    run = Run(tmp_path)
    token = _github_token()
    planted = PNG + f"\ntoken: {token}\n".encode()
    if place == "a picture":
        run.picture("planted.png", planted)
    else:
        run.trace("planted.zip", {"resources/planted.png": planted})

    assert run.gate() == 1

    assert not run.staging.exists()
    output = capsys.readouterr()
    assert "planted" in output.err
    assert "gitleaks" in output.err
    assert token not in output.out + output.err
