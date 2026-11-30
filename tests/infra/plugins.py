"""Wires the framework's pytest plugins. ``tests/conftest.py`` calls this, and so do the
throwaway projects of the plugin unit tests.

With ``Settings`` and ``Timeouts``, these option defaults are the only reads of the
environment.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pytest

from tests.infra.evidence.allure_redaction import install_allure_redaction
from tests.infra.evidence.artifacts import ApprovedBinaries
from tests.infra.evidence.framework_log import FrameworkLog
from tests.infra.evidence.plugin import EvidencePlugin
from tests.infra.evidence.recordings import WORKER_INPUT, RecordingsPlugin, RunRecordings
from tests.infra.evidence.redaction import Redactor
from tests.infra.policy.quarantine import QuarantineError, load_quarantine
from tests.infra.policy.results import ResultsLedger, ResultsPlugin
from tests.infra.policy.selection import (
    MARKERS,
    RunSet,
    SelectionPlugin,
    default_quarantine_file,
)
from tests.infra.timeouts import Timeouts

RETRIES_VARIABLE: Final = "E2E_RETRIES"


@dataclass(frozen=True)
class Evidence:
    redactor: Redactor
    log: FrameworkLog
    approved: ApprovedBinaries
    recordings: RunRecordings


UNSAFE_PLAYWRIGHT_OPTIONS: Final = ("tracing", "video", "screenshot")
"""pytest-playwright's own recordings would be written unscrubbed."""


EVIDENCE: Final = pytest.StashKey[Evidence]()


def add_options(parser: pytest.Parser) -> None:
    group = parser.getgroup("skyhaul")
    group.addoption(
        "--skyhaul-set",
        choices=[s.value for s in RunSet],
        default=RunSet.MAIN.value,
        help="main: everything not quarantined. flaky: only the tests quarantined as flaky.",
    )
    group.addoption(
        "--skyhaul-retries",
        action="store_true",
        default=os.environ.get(RETRIES_VARIABLE, "") == "1",
        help=f"Up to 3 attempts per E2E test (also {RETRIES_VARIABLE}=1). For CI.",
    )
    group.addoption(
        "--skyhaul-results", type=Path, help="Write the run's results to this JSON file."
    )
    group.addoption(
        "--skyhaul-evidence",
        type=Path,
        help="Also copy the artifacts of failed browser tests into this folder.",
    )
    group.addoption(
        "--skyhaul-quarantine", type=Path, help="Quarantine file (default tests/quarantine.yaml)."
    )


def install(config: pytest.Config) -> None:
    for marker in MARKERS:
        config.addinivalue_line("markers", marker)
    for option in UNSAFE_PLAYWRIGHT_OPTIONS:
        if config.getoption(option, default="off") != "off":
            raise pytest.UsageError(
                f"--{option} would write unscrubbed evidence. The framework records failed "
                "tests itself (--skyhaul-evidence keeps a copy)."
            )
    redactor = Redactor()
    recordings = _recordings(config)
    evidence = Evidence(redactor, FrameworkLog(redactor), ApprovedBinaries(), recordings)
    config.stash[EVIDENCE] = evidence
    config.pluginmanager.register(EvidencePlugin(redactor, evidence.log), "skyhaul-evidence")
    if report_dir := config.getoption("allure_report_dir", default=None):
        # Cleanups run last first: this one runs before Allure's.
        config.add_cleanup(install_allure_redaction(report_dir, redactor, evidence.approved))

    run_set = RunSet(config.getoption("--skyhaul-set"))
    retries = bool(config.getoption("--skyhaul-retries"))
    path = config.getoption("--skyhaul-quarantine") or default_quarantine_file(config.rootpath)
    try:
        entries = load_quarantine(path, config.rootpath)
        timeouts = Timeouts.from_env(os.environ)
    except (QuarantineError, ValueError) as exc:
        raise pytest.UsageError(str(exc)) from None
    selection = SelectionPlugin(entries, run_set, retries=retries, test_timeout=timeouts.test)
    config.pluginmanager.register(selection, "skyhaul-selection")
    if not hasattr(config, "workerinput"):  # not an xdist worker: see policy/results.py
        results = ResultsPlugin(
            ResultsLedger(redactor.redact),
            run_set,
            retries=retries,
            path=config.getoption("--skyhaul-results"),
        )
        config.pluginmanager.register(results, "skyhaul-results")


def _recordings(config: pytest.Config) -> RunRecordings:
    worker_input = getattr(config, "workerinput", None)
    if worker_input is not None:
        return RunRecordings(Path(worker_input[WORKER_INPUT]))
    recordings = RunRecordings()
    # Runs at the end of the session, after xdist has stopped its workers, also on Ctrl-C.
    config.add_cleanup(recordings.remove)
    config.pluginmanager.register(RecordingsPlugin(recordings), "skyhaul-recordings")
    return recordings
