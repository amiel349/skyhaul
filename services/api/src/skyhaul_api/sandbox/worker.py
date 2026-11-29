"""The sandbox manager's bounded worker pool: 4 threads per API process run the start and stop
sequences, so a request answers 202 at once. Jobs are in memory only: if the process dies,
the reaper finishes or rolls back what was in flight (STARTING or STOPPING rows older than
2 minutes)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from typing import Any, Final

log = logging.getLogger(__name__)

THREADS: Final = 4


class SandboxWorker:
    def __init__(self, threads: int = THREADS) -> None:
        self._pool = ThreadPoolExecutor(max_workers=threads, thread_name_prefix="sandbox")
        self._lock = threading.Lock()
        self._pending: set[Future[None]] = set()

    def submit(self, job: Callable[..., None], *args: Any) -> None:
        future = self._pool.submit(_logged, job, *args)
        with self._lock:
            self._pending.add(future)
        future.add_done_callback(self._done)

    def drain(self, timeout_s: float) -> bool:
        """Wait until every submitted job has finished (tests, shutdown). False on timeout."""
        with self._lock:
            pending = set(self._pending)
        _, not_done = wait(pending, timeout=timeout_s)
        return not not_done

    def shutdown(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=True)

    def _done(self, future: Future[None]) -> None:
        with self._lock:
            self._pending.discard(future)


def _logged(job: Callable[..., None], *args: Any) -> None:
    try:
        job(*args)
    except Exception:  # a failed job must not vanish silently
        log.exception("sandbox job failed")
