"""The growth cycles seen from outside: one job each, with its diary.

Keyed by the job table, not by `growth_run` (that table only reserves the
clock's day). A job with no result yet (queued, running, crashed) is reported
with empty summary fields instead of failing.
"""
from __future__ import annotations

from dataclasses import dataclass

from domain.growth.ports import GrowthBooks, GrowthEventStore, GrowthLedger
from domain.jobs.job import JobKind
from domain.jobs.ports import JobStore

# `inherit_books` is the job that brings a previous version's books in: it
# keeps a diary and books too.
_READABLE_KINDS = (JobKind.GROWTH_CYCLE, JobKind.INHERIT_BOOKS)


def _summary(job, count: int) -> dict:
    result = job.result or {}
    return {"job_id": job.id, "state": job.state, "created_at": job.created_at,
            "started_at": job.started_at, "finished_at": job.finished_at,
            "cycle": result.get("cycle"), "note": result.get("note"),
            "budget": result.get("budget"), "event_count": count, "error": job.error}


@dataclass
class GrowthRuns:
    jobs: JobStore
    events: GrowthEventStore
    ledger: GrowthLedger
    books: GrowthBooks

    def list(self, limit: int) -> list[dict]:
        """Cycle jobs, newest first, with how many diary events each wrote."""
        found = self.jobs.list_jobs(limit, kind=JobKind.GROWTH_CYCLE)
        counts = self.events.counts([j.id for j in found])
        return [_summary(j, counts.get(j.id, 0)) for j in found]

    def get(self, job_id: str) -> dict | None:
        job = self.jobs.get(job_id)
        if job is None or job.kind not in _READABLE_KINDS:
            return None
        events = self.events.for_cycle(job_id)
        # An inherit job records its books under the source version it read.
        books = (self.books.inherited(job.params.get("from", ""))
                 if job.kind == JobKind.INHERIT_BOOKS else self.books.of_cycle(job_id))
        return {**_summary(job, len(events)), "result": job.result, "events": events,
                "llm_calls": self.ledger.llm_calls(job_id), "books": books}

    def gap_events(self, gap_id: int) -> list[dict]:
        """The diary of one gap across cycles, including the events written
        outside a cycle (a reopen through the API has no cycle)."""
        return self.events.for_gap(gap_id)
