"""Follow a growth ingest: read how it ended and act on it (job `growth_followup`).

The worker is serial and FIFO, so the followup normally runs right after its
ingest. A restart can requeue the ingest behind it: then the followup requeues
itself, at most `MAX_FOLLOWUP_WAITS` times. A restart can also requeue the
followup itself: it acts only on a `pending` attempt, so a second run does
nothing. Nothing here runs against a book whose ingest did not end `completed`:

- `completed`: the book recorded as growth and counted for the gap, its
  literal gold generated, then the attempt completed (in that order: a
  restart in between runs this again, and the three are idempotent), then
  the gap checked. A gap still open stays open, even at `max_book_attempts`:
  only the tune stage makes it stuck, after a tune on the corpus this book
  left.
  An ingest that ended `skipped` is D-j (the book came in another way: not
  growth, no attempt spent) only when the book was already in the acervo at
  launch (`attempt.preexisting`); otherwise it is this growth ingest
  finishing after a restart (the book is `completed` before stage 6), and it
  counts like any completed one.
- `failed` because of the book itself (`failed_attempt_state`: a coverage
  refusal, no indexable fragment): the attempt is `failed`, the book is
  excluded for good, and the next candidate of the shortlist is launched, at
  most `MAX_CHAIN` times in a row, from the same cycle's LLM budget.
- any other end (an outage, a hand cancellation, an ingest that never
  finished): the attempt is `error`, transient. Nothing is excluded and no
  candidate is burnt during the outage: the gap tries again next cycle.

Quota or a cancellation after the attempt ended (in the gap check, in the
next pick) rises with `partial` set to the result so far, so the diary still
gets its `ingest_finished`.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from application.growth.budget import LlmBudget
from application.growth.check_gap import CheckGap
from application.growth.choose_book import ChooseBook
from application.growth.launch_ingest import LaunchIngest
from application.growth.partial import keeps_partial
from domain.growth.books import (INGEST_CANCELLED, INGEST_QUOTA, INGEST_UNFINISHED, Attempt,
                                 failed_attempt_state)
from domain.growth.budget import BudgetExhausted
from domain.growth.ports import (GapStore, GrowthBooks, GrowthLedger, GrowthSettingsStore,
                                 Librarian, RelevanceJudge)
from domain.growth.settings import GrowthSettings
from domain.jobs.job import TERMINAL_STATES, Job, JobKind, JobState
from domain.jobs.ports import JobStore
from shared.exceptions import JobCancelled
from shared.contracts.progress import NullProgress, ProgressReporter

log = logging.getLogger(__name__)

STAGES = ("1/1 follow up",)

MAX_FOLLOWUP_WAITS = 3
MAX_CHAIN = 3


def _named(attempt: Attempt) -> dict:
    """The book and gap of a followup that acted, for the diary (`followup_events`)."""
    return {"book_id": attempt.book_id, "gap_id": attempt.gap_id}


@dataclass
class GrowthFollowup:
    jobs: JobStore
    books: GrowthBooks
    gaps: GapStore
    check_gap: CheckGap
    choose_book: ChooseBook
    launch: LaunchIngest
    settings: GrowthSettingsStore
    ledger: GrowthLedger
    judge_factory: Callable[[GrowthSettings], RelevanceJudge]
    librarian_factory: Callable[[GrowthSettings], Librarian]
    today: Callable[[], date]
    generate_gold: Callable[[int], dict] | None = None
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, params: dict) -> dict:
        self.progress.plan(list(STAGES))
        self.progress.begin_stage(STAGES[0])
        try:
            return self._follow(params)
        finally:
            self.progress.end_stage()

    def _follow(self, params: dict) -> dict:
        attempt = self.books.attempt(params["attempt_id"])
        if attempt is None:
            return {"attempt": None}
        if attempt.state != "pending":
            # Run again by `requeue_running` after a restart: this followup
            # already acted. A completed attempt left unchecked is rechecked
            # by the cycle's step 0, never here.
            return {"attempt": attempt.id, "note": "already followed"}
        job = self.jobs.get(params["ingest_job_id"])
        if job is None or job.state not in TERMINAL_STATES:
            return self._wait(attempt, params)
        if job.state == JobState.COMPLETED:
            return self._completed(attempt, job, params)
        if job.state == JobState.FAILED:
            return self._failed(attempt, job, params)
        # Defensive: IngestBook catches stage 7's errors (quota included), so an
        # ingest ending `quota_exhausted` is not expected today.
        reason = INGEST_QUOTA if job.state == JobState.QUOTA_EXHAUSTED else INGEST_CANCELLED
        self.books.finish_attempt(attempt.id, failed_attempt_state(job.state, ""), reason)
        return {"attempt": attempt.id, **_named(attempt), "ingest": job.state}

    def _wait(self, attempt: Attempt, params: dict) -> dict:
        waits = params.get("waits", 0)
        if waits < MAX_FOLLOWUP_WAITS:
            followup_id = self.jobs.enqueue(JobKind.GROWTH_FOLLOWUP, attempt.book_id,
                                            {**params, "waits": waits + 1})
            self.books.attach_jobs(attempt.id, followup_job_id=followup_id)
            return {"waiting": True, "followup_job_id": followup_id}
        self.books.finish_attempt(attempt.id, failed_attempt_state(None, ""),
                                  INGEST_UNFINISHED)
        return {"attempt": attempt.id, **_named(attempt), "ingest": "unfinished"}

    def _completed(self, attempt: Attempt, job: Job, params: dict) -> dict:
        result = job.result or {}
        skipped = bool(result.get("skipped"))
        out: dict = {"attempt": attempt.id, **_named(attempt), "ingest": job.state,
                     "skipped": skipped}
        came_another_way = skipped and attempt.preexisting
        if came_another_way:
            # The book came in another way (D-j): not growth, no attempt spent.
            self.books.finish_attempt(attempt.id, "completed", "already in the acervo")
        else:
            # Written while the attempt is still pending, so a restart before
            # `finish_attempt` reruns them: the book row is ON CONFLICT DO
            # NOTHING and the count is guarded by the attempt id.
            # Stage 7 ran for a user book; failed fragments leave it `pending`
            # (the rule GrowMind applies), so the mind job annotates the rest.
            annotation = result.get("annotation")
            annotated = (attempt.origin == "user" and isinstance(annotation, dict)
                         and not annotation.get("failed"))
            self.books.record_book(attempt.book_id, attempt.origin, attempt.gap_id, attempt.id,
                                   self.today(), "annotated" if annotated else "pending")
            if attempt.gap_id is not None:
                self.gaps.add_book_attempt(attempt.gap_id, attempt.id)
            # Before `finish_attempt`: a restart in between generates it
            # again (idempotent) rather than leave the book without gold.
            if self.generate_gold is not None:
                out["gold"] = self._gold(attempt.book_id)
            self.books.finish_attempt(attempt.id, "completed")
        if attempt.gap_id is None:
            return out
        gs = self.settings.get()
        budget = LlmBudget(self.ledger, params["cycle_id"], gs.max_llm_calls)
        # The attempt has ended: quota in the check still reports it.
        with keeps_partial(out):
            out["check"] = self.check_gap(attempt.gap_id, self.judge_factory(gs), budget,
                                          attempt.id)
        return out

    def _gold(self, book_id: int) -> dict:
        """Literal gold for the new book: idempotent, and never fatal."""
        try:
            return self.generate_gold(book_id)
        except JobCancelled:
            raise
        except Exception as exc:                                  # noqa: BLE001
            log.warning("growth gold for book %s failed: %s", book_id, exc)
            return {"error": str(exc)}

    def _failed(self, attempt: Attempt, job: Job, params: dict) -> dict:
        state = failed_attempt_state(job.state, job.error)
        self.books.finish_attempt(attempt.id, state, job.error)
        out: dict = {"attempt": attempt.id, **_named(attempt), "ingest": job.state,
                     "next": None}
        chain = params.get("chain", 0)
        if state != "failed" or chain >= MAX_CHAIN:
            # Transient: the next candidate would fail the same way now.
            return out
        tried = (self.books.tried_for_gap(attempt.gap_id) if attempt.gap_id is not None
                 else {attempt.book_id})
        remaining = self.choose_book.remaining(attempt.shortlist, tried)
        gs = self.settings.get()
        cycle_id = params["cycle_id"]
        budget = LlmBudget(self.ledger, cycle_id, gs.max_llm_calls)
        questions = list(attempt.questions)
        # The attempt has ended: quota in the next pick still reports it.
        with keeps_partial(out):
            try:
                choice = self.choose_book.pick(self.librarian_factory(gs), budget, questions,
                                               remaining)
            except BudgetExhausted:
                # The gap waits for the next cycle's budget.
                out["next"] = "budget exhausted"
                return out
            if choice is None:
                return out
            out["next"] = self.launch(choice, attempt.origin, attempt.gap_id, cycle_id,
                                      questions, chain + 1)
        if not self.jobs.list_jobs(1, state=JobState.QUEUED, kind=JobKind.GROWTH_MIND):
            out["mind_job_id"] = self.jobs.enqueue(JobKind.GROWTH_MIND, None,
                                                   {"cycle_id": cycle_id})
        return out
