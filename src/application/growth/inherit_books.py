"""The `inherit_books` job: one ingest per book another version holds.

A new acervo version starts empty; this job fills it from an older one
without touching the older one (the source only reads). Each completed book
of the source that this version neither has nor has queued gets one ingest:

- a book the growth loop brought in keeps its origin: its `growth_book` row
  is written first (no `completed_day`, so it never counts against today's
  `daily_limit`; `mind_phase` pending), and its ingest skips stage 7, which
  the `growth_mind` queued after them runs instead;
- every other book (by hand, by the user) is ingested plainly, stage 7
  included.

A rerun (after a cancellation, or a lost `growth_mind`) queues a fresh
`growth_mind` too while a growth book of the source is still queued or running
here, or an inherited row is not `projected`; with every one projected, none.

Nothing of the source's growth state (gaps, searches, search configurations,
improvements) is carried over: this version measures its own.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterable

from domain.growth.inheritance import GROWTH_ORIGINS, plan_inheritance
from domain.growth.ports import GrowthBooks, InheritSource
from domain.jobs.job import JobKind, JobState
from domain.jobs.ports import JobStore
from shared.contracts.progress import NullProgress, ProgressReporter

STAGES = ("1/1 inherit books",)

# Every queued or running ingest: far more than a queue ever holds.
_ALL_JOBS = 100_000


@dataclass
class InheritBooks:
    source: InheritSource
    jobs: JobStore
    books: GrowthBooks
    completed: Callable[[], Iterable[int]]
    current_version: str
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, from_version: str, job_id: str = "") -> dict:
        if from_version == self.current_version:
            raise ValueError("cannot inherit from the version this process serves")
        self.progress.plan(list(STAGES))
        self.progress.begin_stage(STAGES[0])
        try:
            return self._inherit(from_version, job_id)
        finally:
            self.progress.end_stage()

    def _queued_ingests(self) -> set[int]:
        return {job.book_id
                for state in (JobState.QUEUED, JobState.RUNNING)
                for job in self.jobs.list_jobs(_ALL_JOBS, state=state, kind=JobKind.INGEST)
                if job.book_id is not None}

    def _inherit(self, from_version: str, job_id: str) -> dict:
        self.progress.detail(f"reading the books of acervo {from_version}")
        source_books = self.source.books(from_version)
        queued = self._queued_ingests()
        plan = plan_inheritance(source_books, set(self.completed()), queued)
        # Growth books a run before this one (interrupted, or its mind lost)
        # left on the way: their ingest still queued, or their mind not done.
        unfinished = (any(b.origin in GROWTH_ORIGINS and b.book_id in queued
                          for b in source_books)
                      or any(row["mind_phase"] != "projected"
                             for row in self.books.inherited(from_version)))
        self.progress.set_total(len(plan.growth) + len(plan.plain))
        enqueued = 0
        for book in plan.growth:
            self.progress.detail(f"queueing book {book.book_id} ({book.origin})")
            # The row first: an ingest that skips stage 7 with no row would
            # never reach `growth_mind`, and a failed one leaves the row for
            # it to list as missing.
            self.books.record_book(book.book_id, book.origin, None, None, None, "pending",
                                   inherited_from=from_version)
            self.jobs.enqueue(JobKind.INGEST, book.book_id,
                              {"origin": "growth", "annotate": False,
                               "inherited_from": from_version})
            enqueued += 1
            self.progress.advance()
        for book_id in plan.plain:
            self.progress.detail(f"queueing book {book_id}")
            self.jobs.enqueue(JobKind.INGEST, book_id, {"inherited_from": from_version})
            enqueued += 1
            self.progress.advance()
        result = {"from": from_version, "books": len(source_books),
                  "growth": len(plan.growth), "plain": len(plan.plain),
                  "skipped": len(plan.skipped), "enqueued": enqueued}
        # Always a fresh one after the ingests (FIFO): a `growth_mind` already
        # queued is older than them and would run before they complete. A
        # rerun queues one too while an earlier run's growth books are not
        # all projected; with every one projected, none.
        if plan.growth or unfinished:
            result["mind_job_id"] = self.jobs.enqueue(
                JobKind.GROWTH_MIND, None,
                {"cycle_id": job_id, "inherited_from": from_version})
        return result
