"""The one thread behind a set of fake drones.

It owns the broker channel (a pika connection belongs to one thread) and everything about its
drones. It sends what is scheduled (heartbeats, delayed replies), hands each command to its
drone, and runs what the test asks for. A test's call is posted to this thread and waited
for, so the drones' state has a single owner and needs no lock.

It never polls: it blocks in the channel until a command or a call arrives or the next job is
due. A failure on it is never silent: it is handed to the drones, so their waits end at once,
raised by every later call, and raised again by ``stop``, which fails the test at teardown
even when it called nothing more.
"""

from __future__ import annotations

import contextlib
import heapq
import itertools
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any, Protocol

from pydantic import BaseModel
from skyhaul_contracts.message import Message


class RadioError(AssertionError):
    """The fake drones stopped working, so nothing they were meant to do can be trusted."""


class RadioChannel(Protocol):
    """What the radio needs of ``BrokerChannel``."""

    def open(self, on_command: Callable[[Message[BaseModel]], None]) -> None: ...

    def bind(self, drone_id: str) -> None: ...

    def unbind(self, drone_id: str) -> None: ...

    def publish(self, message: Message[BaseModel]) -> None: ...

    def wait(self, seconds: float | None) -> None: ...

    def wake(self, callback: Callable[[], None]) -> None: ...

    def close(self) -> None: ...


class Receiver(Protocol):
    """A drone, as the radio sees it."""

    @property
    def id(self) -> str: ...

    def receive(self, command: Message[BaseModel]) -> None:
        """On the radio's thread."""

    def radio_failed(self, problem: str) -> None:
        """On the radio's thread: nothing more will arrive."""


class Job:
    """Something scheduled on the radio's thread."""

    def __init__(self, action: Callable[[], None], period_s: float | None) -> None:
        self.action = action
        self.period_s = period_s
        self.cancelled = False

    def cancel(self) -> None:
        """On the radio's thread."""
        self.cancelled = True


class DroneRadio:
    def __init__(
        self,
        channel: RadioChannel,
        *,
        timeout: float,
        redact: Callable[[str], str],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """``timeout`` bounds each thing a caller waits for: opening, one call, stopping."""
        self._channel = channel
        self._timeout = timeout
        self._redact = redact
        self._clock = clock
        self._receivers: dict[str, Receiver] = {}
        self._jobs: list[tuple[float, int, Job]] = []
        self._order = itertools.count()
        self._opened = threading.Event()
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._calls: set[Future[Any]] = set()
        self._failure: str | None = None
        self._done = False
        # Daemon: a thread stuck in a broker call must not keep the test process alive.
        self._thread = threading.Thread(target=self._run, name="fake-drone-radio", daemon=True)

    # -- the test's thread ---------------------------------------------------------------

    def start(self) -> None:
        """Returns once the channel is open."""
        self._thread.start()
        if not self._opened.wait(self._timeout):
            self._stopping.set()
            raise RadioError(f"the fake drones' radio did not open within {self._timeout:g}s")
        self.check()

    def call[T](self, action: Callable[[], T]) -> T:
        """Run ``action`` on the radio's thread and return its result. What it raises is
        raised here, and the radio goes on: a refused call is the caller's mistake."""
        if threading.current_thread() is self._thread:
            return action()
        result: Future[T] = Future()

        def run() -> None:
            try:
                value = action()
            except Exception as exc:
                self._resolve(result, error=exc)
            else:
                self._resolve(result, value=value)

        with self._lock:
            self._require_running()
            self._calls.add(result)
        try:
            self._channel.wake(run)
        except Exception as exc:
            with self._lock:
                self._calls.discard(result)
            self.check()
            raise RadioError(f"the radio cannot be reached: {type(exc).__name__}") from None
        try:
            return result.result(self._timeout)
        except FutureTimeout:
            self.check()
            raise RadioError(f"the radio did not answer within {self._timeout:g}s") from None

    def check(self) -> None:
        """Raise if the radio has failed."""
        with self._lock:
            if self._failure is not None:
                raise RadioError(self._failure)

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    def stop(self) -> None:
        """Stop the thread and close the channel. Raises if the radio failed at any time, or
        does not stop. Safe to call twice."""
        self._stopping.set()
        if self._thread.is_alive():
            # Ends a wait that nothing else would wake. A dead connection ends it itself.
            with contextlib.suppress(Exception):
                self._channel.wake(_nothing)
            self._thread.join(self._timeout)
        if self._thread.is_alive():
            raise RadioError(f"the fake drones' radio did not stop within {self._timeout:g}s")
        self.check()

    # -- the radio's thread --------------------------------------------------------------

    def tune_in(self, receiver: Receiver) -> None:
        """From now on, the commands to ``receiver`` reach it."""
        self._require_own_thread()
        self._channel.bind(receiver.id)
        self._receivers[receiver.id] = receiver

    def tune_out(self, receiver: Receiver) -> None:
        self._require_own_thread()
        if self._receivers.pop(receiver.id, None) is not None:
            self._channel.unbind(receiver.id)

    def send(self, message: Message[BaseModel]) -> None:
        self._require_own_thread()
        self._channel.publish(message)

    def every(self, period_s: float, action: Callable[[], None]) -> Job:
        """``action`` every ``period_s`` seconds, first one period from now."""
        return self._schedule(self._clock() + period_s, Job(action, period_s))

    def after(self, delay_s: float, action: Callable[[], None]) -> Job:
        """``action`` once, ``delay_s`` seconds from now."""
        return self._schedule(self._clock() + delay_s, Job(action, None))

    def _run(self) -> None:
        try:
            self._channel.open(self._deliver)
            self._opened.set()
            while not self._stopping.is_set():
                self._channel.wait(self._run_due())
        except BaseException as exc:
            self._fail(f"the fake drones' radio failed: {type(exc).__name__}: {exc}")
        finally:
            self._close()
            self._opened.set()

    def _run_due(self) -> float | None:
        """Run what is due. Returns the seconds until the next job, None without one."""
        while self._jobs:
            due, _, job = self._jobs[0]
            now = self._clock()
            if not job.cancelled and due > now:
                return due - now
            heapq.heappop(self._jobs)
            if job.cancelled:
                continue
            job.action()
            if job.period_s is not None and not job.cancelled:
                # The next slot of the job's own grid: after a stall it runs once, no burst.
                missed = int((now - due) // job.period_s)
                self._schedule(due + (missed + 1) * job.period_s, job)
        return None

    def _schedule(self, due: float, job: Job) -> Job:
        heapq.heappush(self._jobs, (due, next(self._order), job))
        return job

    def _deliver(self, command: Message[BaseModel]) -> None:
        # A command already on its way when its drone tuned out is dropped, like a real one
        # sent to a drone that was switched off.
        if receiver := self._receivers.get(command.drone_id):
            receiver.receive(command)

    def _resolve(
        self, result: Future[Any], *, value: Any = None, error: Exception | None = None
    ) -> None:
        with self._lock:
            if result not in self._calls:
                return
            self._calls.discard(result)
        if error is None:
            result.set_result(value)
        else:
            result.set_exception(error)

    def _fail(self, problem: str) -> None:
        problem = self._redact(problem)
        with self._lock:
            self._failure = self._failure or problem
        for receiver in self._receivers.values():
            receiver.radio_failed(problem)

    def _close(self) -> None:
        try:
            self._channel.close()
        except Exception as exc:
            if not self._stopping.is_set():
                self._fail(f"the radio's channel did not close: {type(exc).__name__}")
        with self._lock:
            self._done = True
            calls, self._calls = self._calls, set()
            reason = self._failure or "the fake drones' radio has stopped"
        for result in calls:
            result.set_exception(RadioError(reason))

    def _require_running(self) -> None:
        """The caller holds the lock."""
        if self._failure is not None:
            raise RadioError(self._failure)
        if self._done or self._stopping.is_set() or not self._thread.is_alive():
            raise RadioError("the fake drones' radio has stopped")

    def _require_own_thread(self) -> None:
        if threading.current_thread() is not self._thread:
            raise RadioError("only the radio's own thread uses the channel: use call()")


def _nothing() -> None:
    pass
