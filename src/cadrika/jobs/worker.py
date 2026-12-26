"""Doing the jobs of the queue, one at a time in each worker."""

import secrets
import sqlite3
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterator

from cadrika.core.errors import CadrikaError
from cadrika.jobs import queue
from cadrika.jobs.queue import Job
from cadrika.platform.process import stop_politely

__all__ = ["Handle", "do_one", "stop_politely", "work"]

BEAT_SECONDS = 0.5
IDLE_SECONDS = 1.0


class Handle:
    """What a running job tells the queue and hears from it."""

    def __init__(self, job: Job, worker: str) -> None:
        self.job = job
        self._worker = worker
        self._numbers = (0, 0)
        self._stop = threading.Event()
        self._over = threading.Event()
        self._beating = threading.Thread(target=self._beat, daemon=True)

    def __enter__(self) -> Handle:
        self._beating.start()
        return self

    def __exit__(self, *_error: object) -> None:
        self._over.set()
        self._beating.join()
        # Once more: a quick job ends between two beats.
        self._tell()

    def _tell(self) -> None:
        try:
            if not queue.renew(self.job.id, self._worker, *self._numbers):
                self._stop.set()
        except sqlite3.Error:
            # A busy database now is no reason to stop: the lease outlives many beats.
            traceback.print_exc()

    def _beat(self) -> None:
        self._tell()
        while not self._over.wait(BEAT_SECONDS):
            self._tell()

    def progress(self, done: int, total: int) -> None:
        self._numbers = (done, total)

    def cancelled(self) -> bool:
        return self._stop.is_set()

    def started(self, pid: int) -> None:
        queue.add_child(self.job.id, pid)


Run = Callable[[Job, Handle], dict]


def do_one(run: Run, only: str | None = None) -> Job | None:
    """Take one job and do it to its end. None when there is nothing to do."""
    worker = secrets.token_hex(8)
    job = queue.claim(worker, only)
    if job is None:
        return None
    try:
        with Handle(job, worker) as handle:
            answer = run(job, handle)
        queue.finish(job.id, worker, "done", answer=answer)
    except CadrikaError as error:
        state = "cancelled" if error.code == "cancelled" else "failed"
        queue.finish(job.id, worker, state, error=error.as_dict())
    except Exception as error:
        traceback.print_exc(file=sys.stderr)
        unknown = CadrikaError("internal", f"{type(error).__name__}: {error}", applied=None)
        queue.finish(job.id, worker, "failed", error=unknown.as_dict())
    except BaseException:
        queue.give_back(job.id, worker)
        raise
    return queue.get(job.id)


def work(run: Run, *, until_empty: bool) -> Iterator[Job]:
    """Every job as it ends."""
    while True:
        job = do_one(run)
        if job is not None:
            yield job
        elif until_empty:
            return
        else:
            time.sleep(IDLE_SECONDS)
