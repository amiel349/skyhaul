"""Which tests run, how often and for how long.

- Quarantine entries become the ``skyhaul_flaky`` and ``skyhaul_skip`` markers; both may
  also be written on a test.
- The main set skips both, so they stay visible in every report with their reason. The
  flaky set runs only the flaky ones.
- The canary tests, which fail on purpose, run only when asked for.
- With retries on, an E2E test gets up to 3 attempts.
- An E2E test gets the E2E per-test timeout.
- A class that uses ``suite_namespace`` or ``suite_actors`` stays on one xdist worker, so
  it is set up once.

The framework's own unit tests (tests/infra_tests) are never retried and keep the
repository's default timeout.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Final

import pytest

from tests.client.contract import ContractError
from tests.client.transport import ServerError
from tests.infra.policy.quarantine import ISSUE_LINK_RE, QuarantineEntry, QuarantineState

FLAKY_MARKER: Final = "skyhaul_flaky"
SKIP_MARKER: Final = "skyhaul_skip"
REAL_SIM_MARKER: Final = "real_sim"
QUARANTINE_PROPERTY: Final = "quarantine"
TEST_ID_PROPERTY: Final = "skyhaul_test_id"
"""The node id as written: ``--dist loadgroup`` later appends ``@group`` to it."""
SUITE_FIXTURES: Final = frozenset({"suite_namespace", "suite_actors"})
RERUNS: Final = 2
DEFECTS: Final = (ServerError, ContractError)
"""Failures of the system itself, which a passing rerun would hide."""
NEVER_RETRIED: Final = rf"^({'|'.join(defect.__name__ for defect in DEFECTS)}): "
"""What pytest-rerunfailures matches against ``"<type>: <message>"``. A pattern, not the
class: only 16.7 takes a class, and every version takes a pattern."""
UNIT_TESTS: Final = "tests/infra_tests/"
CANARY_TESTS: Final = "tests/canary/"
"""They fail on purpose. Without --skyhaul-canary they are deselected, wherever pytest was
aimed."""
MARKERS: Final = (
    f"{FLAKY_MARKER}(reason): quarantined as flaky; runs only with --skyhaul-set=flaky",
    f"{SKIP_MARKER}(reason, issue): not run until a person removes it; needs an issue link",
    f"{REAL_SIM_MARKER}: needs the real simulator: its flight, battery or injected faults",
)


class RunSet(StrEnum):
    MAIN = "main"
    FLAKY = "flaky"
    ALL = "all"
    """Quarantined tests too: for a stress run (tools/stress.py)."""


class SelectionPlugin:
    def __init__(
        self,
        entries: tuple[QuarantineEntry, ...],
        run_set: RunSet,
        *,
        retries: bool,
        test_timeout: float,
        canary: bool,
    ) -> None:
        self._entries = entries
        self._run_set = run_set
        self._retries = retries
        self._test_timeout = test_timeout
        self._canary = canary

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_makereport(self, call: pytest.CallInfo[None]) -> None:
        """Failures raised together (at a close, or by several fixtures) arrive as a group,
        and pytest-rerunfailures looks at a failure and its cause, never inside a group. So a
        group with a defect names it as its cause."""
        failure = call.excinfo.value if call.excinfo else None
        if isinstance(failure, BaseExceptionGroup) and (defect := _first_defect(failure)):
            failure.__cause__ = defect

    # tryfirst: all collected items are still here, before -k and -m deselect any.
    @pytest.hookimpl(tryfirst=True)
    def pytest_collection_modifyitems(
        self, config: pytest.Config, items: list[pytest.Item]
    ) -> None:
        self._apply_quarantine(config, items)
        for item in items:
            item.user_properties.append((TEST_ID_PROPERTY, item.nodeid))
            _check_skip_markers(item)
            _keep_suite_together(item)
        if not self._canary:
            _leave_out_canaries(config, items)
        self._select(config, items)
        for item in items:
            if not item.nodeid.startswith(UNIT_TESTS):
                self._apply_e2e_limits(item)

    def _apply_quarantine(self, config: pytest.Config, items: list[pytest.Item]) -> None:
        by_id = {entry.test: entry for entry in self._entries}
        matched: set[str] = set()
        for item in items:
            for test_id in {item.nodeid, item.nodeid.partition("[")[0]} & by_id.keys():
                matched.add(test_id)
                _mark(item, by_id[test_id])
        _check_parametrized_ids(config, items, by_id.keys() - matched)

    def _select(self, config: pytest.Config, items: list[pytest.Item]) -> None:
        if self._run_set is RunSet.ALL:
            return
        if self._run_set is RunSet.FLAKY:
            selected = [i for i in items if _has(i, FLAKY_MARKER) and not _has(i, SKIP_MARKER)]
            deselected = [i for i in items if i not in selected]
            items[:] = selected
            config.hook.pytest_deselected(items=deselected)
            for item in items:
                item.user_properties.append((QUARANTINE_PROPERTY, QuarantineState.FLAKY.value))
            return
        for item in items:
            if skip := item.get_closest_marker(SKIP_MARKER):
                why = f"{skip.kwargs['reason']} ({skip.kwargs['issue']})"
                _leave_out(item, QuarantineState.SKIP, why)
            elif flaky := item.get_closest_marker(FLAKY_MARKER):
                why = f"{flaky.kwargs.get('reason', 'no reason given')} (make e2e-flaky runs it)"
                _leave_out(item, QuarantineState.FLAKY, why)

    def _apply_e2e_limits(self, item: pytest.Item) -> None:
        if item.get_closest_marker("timeout") is None:
            item.add_marker(pytest.mark.timeout(self._test_timeout))
        if self._retries:
            # pytest-rerunfailures' marker. A pass after a rerun is reported as flaky. An
            # unexpected 5xx is a server bug, not a flake: it fails at once (run 49495716496
            # hid one behind a passing rerun, issue #319).
            item.add_marker(pytest.mark.flaky(reruns=RERUNS, rerun_except=NEVER_RETRIED))


def _leave_out_canaries(config: pytest.Config, items: list[pytest.Item]) -> None:
    canaries = [item for item in items if item.nodeid.startswith(CANARY_TESTS)]
    if canaries:
        items[:] = [item for item in items if item not in canaries]
        config.hook.pytest_deselected(items=canaries)


def _mark(item: pytest.Item, entry: QuarantineEntry) -> None:
    reason = f"{entry.reason} (since {entry.date.isoformat()})"
    if entry.state is QuarantineState.SKIP:
        item.add_marker(pytest.mark.skyhaul_skip(reason=reason, issue=entry.issue))
    else:
        item.add_marker(pytest.mark.skyhaul_flaky(reason=reason))


def _check_parametrized_ids(
    config: pytest.Config, items: list[pytest.Item], unmatched: set[str]
) -> None:
    """A ``[case]`` entry whose test was collected without that case is stale. Skipped when
    the command line names single tests, because then not every case is collected."""
    if any("::" in argument for argument in config.args):
        return
    collected = {item.nodeid.partition("[")[0] for item in items}
    stale = sorted(t for t in unmatched if "[" in t and t.partition("[")[0] in collected)
    if stale:
        raise pytest.UsageError(
            f"quarantine: unknown test case(s): {', '.join(stale)}. Fix or remove the entry."
        )


def _keep_suite_together(item: pytest.Item) -> None:
    """Spread over workers, a class would be set up on each of them. A group the test names
    itself wins."""
    suite = item.getparent(pytest.Class)
    uses_suite_data = not SUITE_FIXTURES.isdisjoint(getattr(item, "fixturenames", ()))
    if suite is not None and uses_suite_data and not _has(item, "xdist_group"):
        item.add_marker(pytest.mark.xdist_group(name=suite.nodeid))


def _check_skip_markers(item: pytest.Item) -> None:
    for marker in item.iter_markers(SKIP_MARKER):
        reason = str(marker.kwargs.get("reason", "")).strip()
        issue = str(marker.kwargs.get("issue", ""))
        if not reason or not ISSUE_LINK_RE.fullmatch(issue):
            raise pytest.UsageError(
                f"{item.nodeid}: {SKIP_MARKER} needs reason=... and issue=<GitHub issue URL>"
            )


def _has(item: pytest.Item, marker: str) -> bool:
    return item.get_closest_marker(marker) is not None


def _leave_out(item: pytest.Item, state: QuarantineState, why: str) -> None:
    item.add_marker(pytest.mark.skip(reason=f"quarantined ({state.value}): {why}"))
    item.user_properties.append((QUARANTINE_PROPERTY, state.value))


def default_quarantine_file(root: Path) -> Path:
    return root / "tests" / "quarantine.yaml"


def _first_defect(group: BaseExceptionGroup[BaseException]) -> BaseException | None:
    for failure in group.exceptions:
        if isinstance(failure, BaseExceptionGroup):
            if defect := _first_defect(failure):
                return defect
        elif isinstance(failure, DEFECTS):
            return failure
    return None
