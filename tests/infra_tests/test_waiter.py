"""The waiter on a fake clock: pausing advances time, so nothing here waits."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.infra.artifacts.redaction import Redactor
from tests.infra.waiting import Waiter, WaitTimeout


class FakeTime:
    def __init__(self) -> None:
        self.now = 100.0
        self.pauses: list[float] = []

    def clock(self) -> float:
        return self.now

    def pause(self, seconds: float) -> None:
        self.pauses.append(seconds)
        self.now += seconds


@pytest.fixture
def fake() -> FakeTime:
    return FakeTime()


@pytest.fixture
def redactor() -> Redactor:
    return Redactor()


@pytest.fixture
def waiter(fake: FakeTime, redactor: Redactor) -> Waiter:
    return Waiter(timeout=10, redact=redactor.redact, clock=fake.clock, pause=fake.pause)


def _sequence(*values: object) -> Iterator[object]:
    yield from values


def test_returns_the_first_value_that_meets_the_condition(waiter: Waiter, fake: FakeTime) -> None:
    values = _sequence(1, 2, 3, 4)

    found = waiter.wait_until(lambda: next(values), lambda v: v == 3, description="three")

    assert found == 3
    assert fake.pauses == [0.1, 0.2]


def test_the_interval_backs_off_to_one_second_and_the_deadline_holds(
    waiter: Waiter, fake: FakeTime
) -> None:
    with pytest.raises(WaitTimeout):
        waiter.wait_until(lambda: 0, bool, description="never")

    assert fake.pauses[:6] == [0.1, 0.2, 0.4, 0.8, 1.0, 1.0]
    assert sum(fake.pauses) == pytest.approx(10)
    assert fake.pauses[-1] < 1.0  # the last pause ends at the deadline, not after it


def test_a_call_may_set_its_own_timeout(waiter: Waiter, fake: FakeTime) -> None:
    with pytest.raises(WaitTimeout, match=r"after 30\.0s \(limit 30s\)"):
        waiter.wait_until(lambda: 0, bool, description="slow thing", timeout=30)

    assert sum(fake.pauses) == pytest.approx(30)


def test_the_failure_names_the_state_the_time_and_the_redacted_last_value(
    waiter: Waiter, redactor: Redactor
) -> None:
    secret = redactor.secret("".join(["Canary", "Waited"]))

    with pytest.raises(WaitTimeout) as raised:
        waiter.wait_until(
            lambda: {"state": "SENT", "saw": secret.reveal()},
            lambda _: False,
            description="the reply to ARM",
        )

    message = str(raised.value)
    assert "waiting for the reply to ARM after 10.0s" in message
    assert "last value: {'state': 'SENT'" in message
    assert "CanaryWaited" not in message


def test_a_listed_exception_means_not_yet(waiter: Waiter) -> None:
    attempts = _sequence(KeyError("early"), "ready")

    def probe() -> object:
        value = next(attempts)
        if isinstance(value, Exception):
            raise value
        return value

    assert waiter.wait_until(probe, bool, description="ready", ignore=(KeyError,)) == "ready"


def test_a_timeout_reports_the_redacted_last_ignored_error(
    waiter: Waiter, redactor: Redactor
) -> None:
    redactor.register("".join(["Canary", "Errored"]))

    def probe() -> object:
        raise ConnectionError("".join(["refused for ", "Canary", "Errored"]))

    with pytest.raises(WaitTimeout, match="last ignored error: ConnectionError: refused") as raised:
        waiter.wait_until(probe, bool, description="a connection", ignore=(ConnectionError,))

    assert "CanaryErrored" not in str(raised.value)


def test_any_other_exception_is_raised_at_once(waiter: Waiter, fake: FakeTime) -> None:
    def probe() -> object:
        raise PermissionError("denied")

    with pytest.raises(PermissionError):
        waiter.wait_until(probe, bool, description="anything", ignore=(KeyError,))

    assert fake.pauses == []
