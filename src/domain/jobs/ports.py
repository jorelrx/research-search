"""Job persistence interface."""
from __future__ import annotations

from typing import Protocol

from .job import Job


class JobStore(Protocol):

    def enqueue(self, kind: str, book_id: int | None, params: dict) -> str: ...

    def get(self, job_id: str) -> Job | None: ...

    def list_jobs(self, limit: int = 50, *, state: str | None = None,
                  kind: str | None = None,
                  book_id: int | None = None) -> list[Job]:
        """Newest first. The filters narrow before the limit, never after."""

    def claim_next(self) -> Job | None:
        """Take the oldest queued job and mark it running, atomically."""

    def update(self, job_id: str, **fields) -> None:
        """Write the progress columns. Called on a throttle, not per item."""

    def finish(self, job_id: str, state: str, result: dict | None = None,
               error: str = "") -> None: ...

    def resume(self, job_id: str) -> Job | None:
        """A failed, cancelled or quota-stopped job back in the queue, same id;
        None otherwise."""

    def request_cancel(self, job_id: str) -> None: ...

    def cancel_requested(self, job_id: str) -> bool: ...

    def requeue_running(self) -> int:
        """Return jobs orphaned by a restart to the queue. Returns how many."""
