"""Record an attempt and queue its ingest, then the follow-up that watches it
(and queue that follow-up again when it was lost)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from application.growth.choose_book import Choice
from application.growth.diary import GrowthDiary
from domain.growth.books import Attempt
from domain.growth.diary import launch_events
from domain.growth.ports import GrowthBooks
from domain.jobs.job import JobKind, JobState
from domain.jobs.ports import JobStore


@dataclass
class LaunchIngest:
    jobs: JobStore
    books: GrowthBooks
    # Whether the book's ingestion is `completed` now (read at launch).
    ingested: Callable[[int], bool]
    # `book_chosen` and `ingest_launched`, under the cycle; never fails a launch.
    diary: GrowthDiary | None = None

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
        if self.diary is not None:
            self.diary.write(cycle_id, launch_events, attempt_id, book_id, gap_id, origin,
                             choice.reason, choice.candidate.title, ingest_id, followup_id)
        return attempt_id

    def resume_followup(self, attempt: Attempt) -> bool:
        """Resume the attempt's followup when quota stopped it (same job id, no
        new job, no sweep spent). False when the followup is not quota-stopped.
        True when it is, even if someone resumed it between the read and the
        resume: it is queued then, and a second followup must not be added."""
        if not attempt.followup_job_id:
            return False
        job = self.jobs.get(attempt.followup_job_id)
        if job is None or job.state != JobState.QUOTA_EXHAUSTED:
            return False
        self.jobs.resume(job.id)
        return True

    def follow_again(self, attempt: Attempt) -> str:
        """Queue a new followup for an attempt whose followup was lost
        (cancelled by hand, failed): the lost one's params when the job is
        still there (its `chain`), else the attempt's; `waits` from zero.
        The followup acts only on a pending attempt, so a spare one is harmless."""
        lost = self.jobs.get(attempt.followup_job_id) if attempt.followup_job_id else None
        params = dict(lost.params) if lost is not None and lost.params else {"chain": 0}
        params.update(ingest_job_id=attempt.ingest_job_id, attempt_id=attempt.id,
                      cycle_id=params.get("cycle_id") or attempt.cycle_id, waits=0)
        followup_id = self.jobs.enqueue(JobKind.GROWTH_FOLLOWUP, attempt.book_id, params)
        self.books.attach_jobs(attempt.id, followup_job_id=followup_id)
        return followup_id
