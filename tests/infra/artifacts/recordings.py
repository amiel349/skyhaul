"""Where recordings that nobody has checked yet are written: raw traces, videos, and
Playwright's own temporary files (its artifacts and the browser's profile).

The process that runs the session (xdist's controller, or pytest itself without xdist) owns
one private directory per run and removes it when the session ends. Each worker writes into
a folder of its own inside it, so what a killed worker leaves behind goes with the run.
Killing the controller itself leaves the directory behind, readable by its user only.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Final

import pytest

PREFIX: Final = "skyhaul-e2e-unchecked-"
WORKER_INPUT: Final = "skyhaul_recordings"
"""The key under which the controller tells a worker the run's directory."""


class RunRecordings:
    def __init__(self, inherited: Path | None = None) -> None:
        """``inherited`` is the controller's directory, in a worker. Without it this process
        owns the run's directory, made when first asked for."""
        self._directory = inherited
        self._owned = inherited is None

    @property
    def directory(self) -> Path:
        """Mode 700: ``mkdtemp`` makes it for its user alone."""
        if self._directory is None:
            self._directory = Path(tempfile.mkdtemp(prefix=PREFIX))
        return self._directory

    def folder_for(self, worker_id: str) -> Path:
        """A new folder of a worker's own. Its name is kept short: it becomes part of the
        browser's temporary paths, and some of those (sockets) have a length limit."""
        return Path(tempfile.mkdtemp(prefix=f"{worker_id}-", dir=self.directory))

    def remove(self) -> None:
        """Delete the run's directory, if this process owns it."""
        if not self._owned or self._directory is None:
            return
        shutil.rmtree(self._directory, ignore_errors=True)
        if self._directory.exists():
            sys.stderr.write(f"unchecked recordings are left in {self._directory}: delete it\n")
        else:
            self._directory = None


class RecordingsPlugin:
    """In the controller: hands every worker the run's directory, replacements for crashed
    workers included."""

    def __init__(self, recordings: RunRecordings) -> None:
        self._recordings = recordings

    @pytest.hookimpl(optionalhook=True)  # xdist's hook: absent without xdist
    def pytest_configure_node(self, node: Any) -> None:
        node.workerinput[WORKER_INPUT] = str(self._recordings.directory)
