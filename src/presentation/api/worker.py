"""A single daemon thread draining the job queue.

One job at a time on purpose. The worker and the search handlers share one
BGE-M3, and FlagEmbedding does not declare itself thread-safe; serialising here
means a search during an ingestion waits for one fragment's batch — a few
hundred milliseconds — rather than for the whole book.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from domain.jobs.job import Job, JobState
from shared.exceptions import JobCancelled, QuotaExhausted

from .progress import JobProgress

logger = logging.getLogger(__name__)

Handler = Callable[[Job, JobProgress], dict]


class JobWorker:
    def __init__(self, store, registry, handlers: dict[str, Handler],
                 poll_seconds: float = 1.0) -> None:
        self.store = store
        self.registry = registry
        self.handlers = handlers
        self.poll_seconds = poll_seconds
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def recover(self) -> int:
        """Return jobs orphaned by a restart to the queue.

        Called from the lifespan before the loop starts. Safe because the work
        is resumable: a book already completed is skipped without touching the
        network, and the vector stage re-encodes only the missing windows.
        """
        count = self.store.requeue_running()
        if count:
            logger.info("requeued %d job(s) orphaned by a restart", count)
        return count

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="job-worker",
                                        daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                worked = self.run_once()
            except Exception:                                      # noqa: BLE001
                # The loop outliving a bug matters more than the bug: a dead
                # worker thread leaves every future job stuck in `queued` with
                # nothing in the logs to say why.
                logger.exception("worker loop raised; continuing")
                worked = False
            if not worked:
                # Polling rather than LISTEN/NOTIFY: a second of latency costs
                # nothing with one operator, and NOTIFY wants a dedicated
                # connection held open for the life of the process.
                self._stop.wait(self.poll_seconds)

    def run_once(self) -> bool:
        """Claim and run one job. False means the queue was empty."""
        job = self.store.claim_next()
        if job is None:
            return False

        progress = JobProgress(job.id, self.store, self.registry, notes=job.notes)
        handler = self.handlers.get(job.kind)
        if handler is None:
            self.store.finish(job.id, JobState.FAILED,
                              error=f"unknown job kind {job.kind!r}")
            return True

        started = time.monotonic()
        try:
            result = handler(job, progress)
        except JobCancelled as cancelled:
            self._finish(job.id, JobState.CANCELLED, _partial(cancelled), str(cancelled))
        except QuotaExhausted as spent:
            # Not a failure: the provider's quota ran out. What was done is
            # stored and the job resumes from it (`POST /jobs/{id}/resume`).
            logger.warning("job %s stopped: %s", job.id, spent)
            result = _partial(spent) or {}
            if spent.resets_at:
                result = {**result, "quota_resets_at": spent.resets_at}
            self._finish(job.id, JobState.QUOTA_EXHAUSTED, result or None, str(spent))
        except Exception as error:                                 # noqa: BLE001
            logger.exception("job %s failed", job.id)
            self._finish(job.id, JobState.FAILED, _partial(error), str(error))
        else:
            self._finish(job.id, JobState.COMPLETED, {
                **(result or {}),
                "took_seconds": round(time.monotonic() - started, 1),
            }, "")
        # Streams decide "finished" from Postgres, so the live snapshot has
        # no reader left; kept, it would replay this run's stage and counts
        # to whoever follows the job once it is resumed.
        self.registry.drop(job.id)
        return True

    def _finish(self, job_id: str, state: JobState, result: dict | None,
                error: str) -> None:
        """Close a job with its result (a stopped one: what it had done). A
        result the store cannot write (not JSON) never leaves the job
        `running`: it is closed again without it."""
        try:
            self.store.finish(job_id, state, result=result, error=error)
        except (TypeError, ValueError):
            if result is None:
                raise
            logger.warning("job %s: partial result not stored", job_id, exc_info=True)
            self.store.finish(job_id, state, error=error)


def _partial(error: BaseException) -> dict | None:
    """What a stopped run had done (`partial`, set by the use cases that keep
    one), so a stopped job still shows it; None when there is none."""
    partial = getattr(error, "partial", None)
    return partial if isinstance(partial, dict) else None
