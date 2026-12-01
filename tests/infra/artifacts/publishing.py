"""Where a failed test's artifacts go: a folder on disk (for debugging on this machine) and
the Allure report. Only artifacts that passed their check get to either.

Allure's writer withholds every binary file by default (``allure_redaction.py``). An artifact
that passed is approved here by its digest, so exactly those bytes may pass.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

import allure

from tests.infra.artifacts.leak_check import LeakCheck, UnsafeArtifact
from tests.infra.artifacts.redaction import Redactor
from tests.infra.artifacts.trace_scrubber import TraceScrubber

_UNSAFE_IN_NAMES: Final = re.compile(r"[^A-Za-z0-9._-]+")
MAX_NAME_LENGTH: Final = 150


def safe_name(text: str) -> str:
    """``text`` (a test id, a label) as one file or folder name."""
    name = _UNSAFE_IN_NAMES.sub("-", text).strip("-.")
    if len(name) <= MAX_NAME_LENGTH:
        return name or "unnamed"
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    return f"{name[-MAX_NAME_LENGTH:]}-{digest}"


def attempt_folder(base: Path, test_id: str, attempt: int) -> Path:
    """Where the artifacts of one attempt of a test go. One folder per attempt: a rerun must
    not overwrite why the first one failed."""
    return base / safe_name(test_id) / f"attempt-{attempt}"


class ApprovedBinaries:
    """The digests of the binaries that passed their check in this process."""

    def __init__(self, record: Path | None = None) -> None:
        """``record`` is a folder that also gets each digest, in a file per process. It is how
        the upload gate (tools/upload_gate.py), which runs after the tests, knows which bytes
        were approved. It holds digests only and is never uploaded."""
        self._digests: set[bytes] = set()
        self._record = record

    def approve(self, data: bytes) -> None:
        digest = hashlib.sha256(data)
        self._digests.add(digest.digest())
        if self._record is not None:
            self._record.mkdir(parents=True, exist_ok=True)
            with (self._record / f"{os.getpid()}.sha256").open("a") as file:
                file.write(f"{digest.hexdigest()}\n")

    def __contains__(self, data: bytes) -> bool:
        return hashlib.sha256(data).digest() in self._digests


Attach = Callable[[bytes, str, str], None]
"""Adds bytes to the report under a name, with a file extension."""


def attach_to_allure(data: bytes, name: str, extension: str) -> None:
    kinds: dict[str, Any] = {
        "txt": allure.attachment_type.TEXT,
        "png": allure.attachment_type.PNG,
        "webm": allure.attachment_type.WEBM,
    }
    if kind := kinds.get(extension):
        allure.attach(data, name=name, attachment_type=kind)
    else:
        allure.attach(data, name=name, extension=extension)


class TestArtifacts:
    """The artifacts of one attempt of one test."""

    __test__ = False  # not a test, whatever the name looks like to pytest

    def __init__(
        self,
        redactor: Redactor,
        approved: ApprovedBinaries,
        directory: Path | None,
        workspace: Path,
        attach: Attach = attach_to_allure,
    ) -> None:
        """``directory`` gets a copy of what is kept; None keeps it only in the report.
        ``workspace`` is a private folder for unchecked files."""
        self._redactor = redactor
        self._approved = approved
        self._directory = directory
        self._workspace = workspace
        self._attach = attach
        self._leak_check = LeakCheck(redactor)
        self._scrubber = TraceScrubber(redactor, self._leak_check)

    def text(self, name: str, content: str) -> None:
        self._keep(self._redactor.redact(content).encode(), name, "txt")

    def trace(self, name: str, raw: Path) -> None:
        """Scrub the unchecked trace ``raw``, keep the safe copy and delete ``raw``."""
        clean = self._workspace / f"{secrets.token_hex(8)}.zip"
        try:
            self._scrubber.scrub(raw, clean)
            self._keep_binary(clean.read_bytes(), name, "zip")
        except UnsafeArtifact as exc:
            self.withhold(name, str(exc))
        finally:
            raw.unlink(missing_ok=True)
            clean.unlink(missing_ok=True)

    def picture(self, name: str, data: bytes, extension: str) -> None:
        """A screenshot or a video. Its pixels cannot be searched: the caller makes sure no
        secret was on screen. Its bytes can, and are."""
        try:
            self._leak_check.require_clean(data, name)
        except UnsafeArtifact as exc:
            self.withhold(name, str(exc))
        else:
            self._keep_binary(data, name, extension)

    def withhold(self, name: str, reason: str) -> None:
        self.text(f"{name} withheld", f"{name} was withheld: {reason}\n")

    def _keep_binary(self, data: bytes, name: str, extension: str) -> None:
        self._approved.approve(data)
        self._keep(data, name, extension)

    def _keep(self, data: bytes, name: str, extension: str) -> None:
        if self._directory is not None:
            self._directory.mkdir(parents=True, exist_ok=True)
            (self._directory / f"{safe_name(name)}.{extension}").write_bytes(data)
        self._attach(data, name, extension)
