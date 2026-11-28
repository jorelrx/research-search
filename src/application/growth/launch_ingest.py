"""Record an attempt and queue its ingest, then the follow-up that watches it."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from application.growth.choose_book import Choice
from domain.growth.books import Attempt
from domain.growth.ports import GrowthBooks
from domain.jobs.job import JobKind
from domain.jobs.ports import JobStore


@dataclass
class LaunchIngest:
    jobs: JobStore
    books: GrowthBooks
    # Whether the book's ingestion is `completed` now (read at launch).
    ingested: Callable[[int], bool]

    def __call__(self, choice: Choice, origin: str, gap_id: int | None,
                 cycle_id: str, questions: list[str], chain: int = 0) -> int:
        book_id = choice.candidate.book_id
        attempt_id = self.books.start_attempt(Attempt(
            gap_id, book_id, origin, "pending", choice.reason, choice.shortlist,
            tuple(questions), cycle_id, preexisting=self.ingested(book_id)))
        ingest_id = self.jobs.enqueue(JobKind.INGEST, book_id, {
            "origin": "user" if origin == "user" else "growth",
            "annotate": origin == "user", "gap_id": gap_id, "attempt_id": attempt_id})
        followup_id = self.jobs.enqueue(JobKind.GROWTH_FOLLOWUP, book_id, {
            "ingest_job_id": ingest_id, "attempt_id": attempt_id,
            "cycle_id": cycle_id, "waits": 0, "chain": chain})
        self.books.attach_jobs(attempt_id, ingest_id, followup_id)
        return attempt_id
