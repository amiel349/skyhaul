"""Recordings nobody has checked must not outlive the run, also when the process that made
them is killed before it could clean up."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.e2e.ui.infra.browser import playwright_with_temp_files_in
from tests.infra.artifacts.recordings import PREFIX, RunRecordings
from tests.infra_tests.conftest import Project

_KILLED_WORKER = """
import os, signal, stat
from pathlib import Path
from tests.infra import plugins

def test_records_then_the_worker_is_killed(request, worker_id):
    recordings = request.config.stash[plugins.ARTIFACTS].recordings
    folder = recordings.folder_for(worker_id)
    (folder / "unchecked.webm").write_bytes(b"never scrubbed")
    mode = stat.S_IMODE(recordings.directory.stat().st_mode)
    Path("{notes}").write_text(f"{{recordings.directory}}\\n{{mode:o}}")
    os.kill(os.getpid(), signal.SIGKILL)

def test_another(): pass
"""


def test_the_controller_removes_what_a_killed_worker_recorded(project: Project) -> None:
    notes = project.root / "notes"
    project.write("tests/test_killed.py", _KILLED_WORKER.format(notes=notes))

    result = project.run("-n", "2")

    directory, mode = notes.read_text().splitlines()
    result.stdout.fnmatch_lines(["*crashed while running*"])
    assert Path(directory).name.startswith(PREFIX)
    assert mode == "700"
    assert not Path(directory).exists()


def test_a_run_without_xdist_removes_its_own_directory(project: Project) -> None:
    notes = project.root / "notes"
    project.write(
        "tests/test_alone.py",
        "from pathlib import Path\n"
        "from tests.infra import plugins\n"
        "def test_x(request):\n"
        "    folder = request.config.stash[plugins.ARTIFACTS].recordings.folder_for('master')\n"
        "    (folder / 'unchecked.zip').write_bytes(b'x')\n"
        f"    Path({str(notes)!r}).write_text(str(folder.parent))\n",
    )

    project.run().assert_outcomes(passed=1)

    assert not Path(notes.read_text()).exists()


@pytest.fixture
def controller() -> Iterator[RunRecordings]:
    """The controller's recordings; its directory is removed after the test, also a failed one."""
    controller = RunRecordings()
    yield controller
    controller.remove()


def test_a_worker_gets_a_folder_inside_the_controllers_directory_and_never_removes_it(
    controller: RunRecordings,
) -> None:
    worker = RunRecordings(inherited=controller.directory)
    folder = worker.folder_for("gw1")
    worker.remove()

    assert folder.parent == controller.directory
    assert folder.name.startswith("gw1-")
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    controller.remove()
    assert not folder.exists()


@pytest.mark.parametrize("before", ["/somewhere/else", None])
def test_only_playwrights_driver_gets_the_private_temporary_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, before: str | None
) -> None:
    if before is None:
        monkeypatch.delenv("TMPDIR", raising=False)
    else:
        monkeypatch.setenv("TMPDIR", before)
    seen: list[str | None] = []

    def start() -> Any:
        seen.append(os.environ.get("TMPDIR"))

    playwright_with_temp_files_in(tmp_path / "tmp", start)()

    assert seen == [str(tmp_path / "tmp")]
    assert (tmp_path / "tmp").is_dir()
    assert os.environ.get("TMPDIR") == before
