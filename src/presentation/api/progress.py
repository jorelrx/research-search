"""A ProgressReporter that writes to a job record instead of a terminal.

`IngestBook`, `StoreVectors` and `ReindexBook` already take a
`ProgressReporter`, already report through it, and already close every stage
under `except BaseException`. Swapping the renderer for this one is the whole
integration — not one use case changes.
"""
from __future__ import annotations

import time
from contextlib import nullcontext
from typing import ContextManager

from shared.exceptions import JobCancelled

_PUBLISHED = ("stages", "stage", "stage_index", "done", "total", "detail", "notes")


class JobProgress:
    """Implements shared.contracts.progress.ProgressReporter."""

    def __init__(self, job_id: str, store, registry,
                 throttle_seconds: float = 1.0,
                 notes: list[str] | None = None) -> None:
        """`notes` are the ones the job already has — `resumed after: …` on a
        resumed job — so the run appends to them rather than writing over
        them."""
        self.job_id = job_id
        self.store = store
        self.registry = registry
        self.throttle_seconds = throttle_seconds
        self._last_write = 0.0
        self._state: dict = {
            "job_id": job_id, "stages": [], "stage": "", "stage_index": None,
            "done": 0, "total": None, "detail": "", "notes": list(notes or []),
        }

    # -- ProgressReporter -------------------------------------------------

    def paused(self) -> ContextManager[None]:
        """No terminal to yield, so nothing to pause."""
        return nullcontext()

    def plan(self, labels: list[str]) -> None:
        self._state["stages"] = list(labels)
        self._publish(force=True)

    def begin_stage(self, label: str, total: int | None = None) -> None:
        stages = self._state["stages"]
        self._state.update({
            "stage": label, "done": 0, "total": total, "detail": "",
            "stage_index": stages.index(label) if label in stages else None,
        })
        self._publish(force=True)

    def set_total(self, total: int) -> None:
        self._state["total"] = total
        self._publish(force=True)

    def advance(self, amount: int = 1) -> None:
        """The one call every long loop makes, so it is where cancellation is
        read. Granularity is one fragment — acceptable, because the work is
        resumable and partial state only costs re-encoding what is missing."""
        if self.store.cancel_requested(self.job_id):
            raise JobCancelled(f"job {self.job_id} cancelled")
        self._state["done"] += amount
        self._publish()

    def detail(self, text: str) -> None:
        self._state["detail"] = text
        self._publish()

    def end_stage(self, summary: str = "") -> None:
        self._state["detail"] = ""
        if summary:
            self._state["notes"].append(summary)
        self._publish(force=True)

    def note(self, text: str) -> None:
        self._state["notes"].append(text)
        self._publish(force=True)

    # -- internals --------------------------------------------------------

    def _publish(self, force: bool = False) -> None:
        """Memory every time; Postgres on a throttle.

        A book of 1200 fragments would otherwise be 1200 UPDATEs, buying a
        durability guarantee nobody needs — a crash re-queues the job and the
        work resumes from what Qdrant already holds.
        """
        snapshot = dict(self._state)
        snapshot["notes"] = list(self._state["notes"])
        snapshot["stages"] = list(self._state["stages"])
        self.registry.put(self.job_id, snapshot)

        now = time.monotonic()
        if not force and now - self._last_write < self.throttle_seconds:
            return
        self._last_write = now
        self.store.update(self.job_id,
                          **{key: self._state[key] for key in _PUBLISHED})
