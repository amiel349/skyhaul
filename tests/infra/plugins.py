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

from tests.infra.artifacts.allure_redaction import install_allure_redaction
from tests.infra.artifacts.framework_log import FrameworkLog
from tests.infra.artifacts.plugin import ArtifactsPlugin
from tests.infra.artifacts.publishing import ApprovedBinaries, TestArtifacts, attempt_folder
from tests.infra.artifacts.recordings import WORKER_INPUT, RecordingsPlugin, RunRecordings
from tests.infra.artifacts.redaction import Redactor
from tests.infra.artifacts.service_logs import ServiceLogCollector
from tests.infra.artifacts.stack_logs import E2EStackLogs
from tests.infra.policy.quarantine import QuarantineError, load_quarantine
from tests.infra.policy.results import ResultsLedger, ResultsPlugin
from tests.infra.policy.selection import (
    MARKERS,
    RunSet,
    SelectionPlugin,
    default_quarantine_file,
)
from tests.infra.timeouts import Timeouts
from tools.e2e_stack import SERVICE_LOGS_E2E_STACK, SERVICE_LOGS_VARIABLE, Stack

RETRIES_VARIABLE: Final = "E2E_RETRIES"


@dataclass(frozen=True)
class RunArtifacts:
    redactor: Redactor
    log: FrameworkLog
    approved: ApprovedBinaries
    recordings: RunRecordings


UNSAFE_PLAYWRIGHT_OPTIONS: Final = ("tracing", "video", "screenshot")
"""pytest-playwright's own recordings would be written unscrubbed."""


ARTIFACTS: Final = pytest.StashKey[RunArtifacts]()


def add_options(parser: pytest.Parser) -> None:
    group = parser.getgroup("skyhaul")
    group.addoption(
        "--skyhaul-set",
        choices=[s.value for s in RunSet],
        default=RunSet.MAIN.value,
        help="main: everything not quarantined. flaky: only the tests quarantined as flaky. "
        "all: nothing is left out.",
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
        "--skyhaul-artifacts",
        type=Path,
        help="Also copy the artifacts of failed browser tests into this folder.",
    )
    group.addoption(
        "--skyhaul-approvals",
        type=Path,
        help="Record the digests of approved binaries in this folder, for the upload gate.",
    )
    group.addoption(
        "--skyhaul-service-logs",
        choices=[SERVICE_LOGS_E2E_STACK],
        default=os.environ.get(SERVICE_LOGS_VARIABLE) or None,
        help="Where a failed test's API and ingestor log lines are read from (make e2e sets it).",
    )
    group.addoption(
        "--skyhaul-canary",
        action="store_true",
        help="Also run tests/canary, which fails on purpose to show what a failure leaves.",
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
                f"--{option} would write unscrubbed artifacts. The framework records failed "
                "tests itself (--skyhaul-artifacts keeps a copy)."
            )
    redactor = Redactor()
    recordings = _recordings(config)
    approved = ApprovedBinaries(config.getoption("--skyhaul-approvals"))
    run = RunArtifacts(redactor, FrameworkLog(redactor), approved, recordings)
    config.stash[ARTIFACTS] = run
    if report_dir := config.getoption("allure_report_dir", default=None):
        # Cleanups run last first: this one runs before Allure's.
        config.add_cleanup(install_allure_redaction(report_dir, redactor, run.approved))

    run_set = RunSet(config.getoption("--skyhaul-set"))
    retries = bool(config.getoption("--skyhaul-retries"))
    path = config.getoption("--skyhaul-quarantine") or default_quarantine_file(config.rootpath)
    try:
        entries = load_quarantine(path, config.rootpath)
        timeouts = Timeouts.from_env(os.environ)
    except (QuarantineError, ValueError) as exc:
        raise pytest.UsageError(str(exc)) from None
    artifacts = ArtifactsPlugin(
        redactor,
        run.log,
        _service_logs(config, redactor, timeouts),
        lambda item: item_artifacts(item, run.recordings.directory),
    )
    config.pluginmanager.register(artifacts, "skyhaul-artifacts")
    selection = SelectionPlugin(
        entries,
        run_set,
        retries=retries,
        test_timeout=timeouts.test,
        canary=bool(config.getoption("--skyhaul-canary")),
    )
    config.pluginmanager.register(selection, "skyhaul-selection")
    if not hasattr(config, "workerinput"):  # not an xdist worker: see policy/results.py
        results = ResultsPlugin(
            ResultsLedger(redactor.redact),
            run_set,
            retries=retries,
            path=config.getoption("--skyhaul-results"),
        )
        config.pluginmanager.register(results, "skyhaul-results")


def item_artifacts(item: pytest.Item, workspace: Path) -> TestArtifacts:
    """The artifacts of the running attempt of ``item``."""
    run = item.config.stash[ARTIFACTS]
    folder: Path | None = item.config.getoption("--skyhaul-artifacts")
    if folder is not None:
        # pytest-rerunfailures counts the attempts from 1.
        folder = attempt_folder(folder, item.nodeid, getattr(item, "execution_count", 1))
    return TestArtifacts(run.redactor, run.approved, folder, workspace)


def _service_logs(
    config: pytest.Config, redactor: Redactor, timeouts: Timeouts
) -> ServiceLogCollector | None:
    if config.getoption("--skyhaul-service-logs") is None:
        return None
    return ServiceLogCollector(E2EStackLogs(Stack(), timeout=timeouts.http), redactor)


def _recordings(config: pytest.Config) -> RunRecordings:
    worker_input = getattr(config, "workerinput", None)
    if worker_input is not None:
        return RunRecordings(Path(worker_input[WORKER_INPUT]))
    recordings = RunRecordings()
    # Runs at the end of the session, after xdist has stopped its workers, also on Ctrl-C.
    config.add_cleanup(recordings.remove)
    config.pluginmanager.register(RecordingsPlugin(recordings), "skyhaul-recordings")
    return recordings
