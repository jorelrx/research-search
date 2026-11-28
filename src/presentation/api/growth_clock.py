"""The daily clock of the growth loop: one `growth_cycle` job per day.

Runs only in the process holding the version's worker lock (the lifespan
decides). Every `interval` seconds it reads the settings: disabled, or before
`daily_at` (local time), it does nothing; otherwise it claims the day in
`growth_run` and enqueues the cycle. The claim is the lock: a restart after
the hour finds the day taken and enqueues nothing. A claim whose enqueue then
fails leaves the day taken; `POST /growth/run` is the manual way out.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime

from domain.growth.ports import GrowthSettingsStore
from domain.jobs.job import JobKind

logger = logging.getLogger(__name__)


class GrowthClock:
    def __init__(self, store: GrowthSettingsStore, jobs,
                 now: Callable[[], datetime] = datetime.now,
                 interval: float = 60.0) -> None:
        self._store = store
        self._jobs = jobs
        self._now = now
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def tick(self) -> str | None:
        """The id of the job enqueued now, or None."""
        gs = self._store.get()
        if not gs.enabled:
            return None
        now = self._now()
        # Both sides are zero-padded HH:MM, so string order is time order.
        if now.strftime("%H:%M") < gs.daily_at:
            return None
        today = now.date()
        if not self._store.claim_day(today):
            return None
        try:
            job_id = self._jobs.enqueue(JobKind.GROWTH_CYCLE, None,
                                        {"day": today.isoformat()})
        except Exception:
            logger.exception("growth cycle of %s claimed but not enqueued; "
                             "POST /growth/run starts it by hand", today)
            raise
        self._store.set_day_job(today, job_id)
        logger.info("growth cycle of %s enqueued as job %s", today, job_id)
        return job_id

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="growth-clock",
                                         daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:                              # noqa: BLE001
                logger.warning("growth clock tick failed: %s", exc)
            self._stop.wait(self._interval)
