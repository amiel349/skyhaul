"""The test harness's reader of a simulator's log (``SimProcess.logs``): it reads while the
simulator writes, so a half-written last line must not fail a test (CI run 49759849862)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest

from .conftest import SimProcess

pytestmark = pytest.mark.integration


def test_a_last_line_still_being_written_is_left_for_the_next_read(tmp_path: Path) -> None:
    log = tmp_path / "sim.log"
    log.write_text('{"msg": "consuming commands"}\nnot json: a traceback line\n{"msg": "draini')
    sim = SimProcess(Mock(), log, Mock())

    first = sim.logs()
    with log.open("a") as more:
        more.write('ng"}\n')

    assert [line["msg"] for line in first] == ["consuming commands"]
    assert [line["msg"] for line in sim.logs()] == ["consuming commands", "draining"]
