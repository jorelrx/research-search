"""Stage `5/7 grow`: bring a book in for the gaps, or without demand.

In order, each step reading the state the previous one left:

0. **Lost followups, then deferred checks** (D-h). A pending attempt whose
   ingest and followup both ended (the followup cancelled by hand, failed)
   holds no slot and would stay pending for ever: its followup is queued
   again (`swept`), at most `MAX_SWEEPS` times, then the attempt ends
   `error`. Then every completed attempt whose gap check was deferred is
   checked again before any book is chosen (a gap it closes is listed in
   `closed`, which the diary reads); a gap still open after it
   stays open (at `max_book_attempts` only the tune stage makes it stuck,
   after a tune that ran after its last book attempt). A gap whose
   check is deferred again gets no new book this cycle (the book already in
   may close it), unless that check has now been deferred `MAX_DEFERRALS` times: the
   attempt is checked `deferred_out` and the gap is no longer held (not
   settled either: a broken acervo says nothing about the gap).
   Only a broken rerun or a judge failure that is not quota counts as a
   deferral; running out of budget or quota never does.
1. **Slots**: the daily limit, less today's growth books and the growth
   ingests still pending (a second cycle on the same day sees the first one's).
2. **Demand**: each gap of the queue (user gaps first) gets a shortlist and a
   choice. A gap at `max_book_attempts` gets none: it waits for the tune
   stage, never a book past the max; a missing one there with no tune since
   its last book attempt is listed in `awaiting_tune` (E-j). No candidate
   spends a book attempt (D-c), and leaves the gap open even at the limit; a
   book search that failed (an outage) spends none and the gap waits. A user
   gap takes no slot.

The result lists `incomplete_books`: growth books whose ingestion has not
completed. They stay excluded as candidates, but the measurement set and the
diagnosis only read books whose ingestion completed.
3. **Citation** (6.7.1), only when a slot is left and no counted book was
   launched: the most quoted author the acervo does not hold, by an author
   search; an author Gutendex holds nothing of is skipped for good (never
   one whose search failed).
4. **Inventor** (6.7.2): when citations gave nothing, or every
   `invent_every` cycles. A failure other than quota, budget or
   cancellation is recorded (`invented = {"failed": ...}`) and spends the
   turn; the cycle goes on.

Nothing is ingested here: `LaunchIngest` queues the ingest and its followup.
`BudgetExhausted` ends the stage with what was done (`budget_exhausted`);
`AnnotatorUnavailable` and `JobCancelled` rise with `partial` set to it.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from application.growth.budget import LlmBudget
from application.growth.check_gap import CheckGap
from application.growth.choose_book import ChooseBook
from application.growth.invent_questions import InventQuestions
from application.growth.launch_ingest import LaunchIngest
from application.growth.partial import keeps_partial
from domain.annotation.anchor import concept_key
from domain.growth.books import (DEFERRED_OUT, FOLLOWUP_LOST, Attempt, cited_authors,
                                 deferred_out)
from domain.growth.budget import BudgetExhausted
from domain.growth.gaps import GapSummary, waiting_for_tune
from domain.growth.ports import (CitationSource, GapStore, GrowthBooks, GrowthLedger,
                                 Librarian, QuestionInventor, RelevanceJudge)
from domain.growth.records import book_origin_of
from domain.growth.settings import GrowthSettings
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import AnnotatorUnavailable, JobCancelled

log = logging.getLogger(__name__)

MAX_AUTHORS_PER_CYCLE = 5
MAX_QUESTIONS_PER_GAP = 5
MAX_QUOTES_PER_AUTHOR = 5

_MAX_FAILURES_IN_A_ROW = 3

# Followups queued again for one attempt before it ends `error`.
MAX_SWEEPS = 3


class _LibrarianFailed(Exception):
    """The librarian failed in a way that is not quota (a malformed reply, a
    book outside the shortlist): the gap or author waits for the next cycle."""


def _ask_librarian(call: Callable):
    """Run one librarian step; quota, budget and cancellation rise as they are."""
    try:
        return call()
    except (BudgetExhausted, AnnotatorUnavailable, JobCancelled):
        raise
    except Exception as exc:                                      # noqa: BLE001
        raise _LibrarianFailed(str(exc)) from exc


@dataclass
class GrowBooks:
    """Never opens a stage: the cycle that calls it owns the numbering."""

    gaps: GapStore
    books: GrowthBooks
    choose_book: ChooseBook
    launch: LaunchIngest
    check_gap: CheckGap
    citations: CitationSource
    invent: InventQuestions
    ledger: GrowthLedger
    today: Callable[[], date]
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, gs: GrowthSettings, librarian: Librarian, inventor: QuestionInventor,
                 judge: RelevanceJudge, budget: LlmBudget, cycle_number: int) -> dict:
        out: dict = {"swept": 0, "resumed": 0, "rechecked": 0, "closed": [], "deferred_out": [],
                     "launched": [],
                     "no_candidate": [], "failed": 0, "citation": None,
                     "invented": None, "awaiting_tune": [],
                     # In the acervo, so never chosen again, but outside the
                     # measurement and the diagnosis until their ingest completes.
                     "incomplete_books": self.books.incomplete_books()}
        # Quota or a cancellation carries what was done (the gaps closed).
        with keeps_partial(out):
            try:
                self._sweep(out)
                deferred = self._recheck(judge, budget, out)
                slots = max(0, gs.daily_limit - self.books.counted_on(self.today())
                            - self.books.pending_counted())
                slots, counted = self._demand(gs, librarian, budget, slots, deferred, out)
                citation_ran = slots > 0 and not counted
                if citation_ran:
                    out["citation"] = self._citation(librarian, budget, out)
                citation_gave_nothing = citation_ran and out["citation"]["book_id"] is None
                if gs.invent_count > 0 and (
                        citation_gave_nothing
                        or cycle_number - self.ledger.last_invented() >= gs.invent_every):
                    self.progress.detail("inventing questions")
                    out["invented"] = self._invent(inventor, judge, budget, gs)
                    self.ledger.set_last_invented(cycle_number)
            except BudgetExhausted:
                out["budget_exhausted"] = True
        return out

    def _invent(self, inventor: QuestionInventor, judge: RelevanceJudge, budget: LlmBudget,
                gs: GrowthSettings) -> dict:
        """A failure that is not quota, budget or cancellation (a malformed
        reply, a store error) is recorded and the cycle goes on; the turn is
        spent anyway, so a broken inventor does not retry every cycle."""
        try:
            return self.invent(inventor, judge, budget, gs.invent_count, gs.gap_merge_score)
        except (AnnotatorUnavailable, JobCancelled, BudgetExhausted):
            raise
        except Exception as exc:                                  # noqa: BLE001
            log.warning("inventing questions failed: %s", exc)
            return {"failed": str(exc)}

    def _sweep(self, out: dict) -> None:
        """The sweep is counted before the enqueue: a crash in between still
        spends one, so the bound holds."""
        for attempt in self.books.orphans():
            if self.launch.resume_followup(attempt):
                # Quota stopped it, not a loss: resumed in place, no sweep spent.
                out["resumed"] += 1
                continue
            if attempt.sweeps >= MAX_SWEEPS:
                self.books.finish_attempt(attempt.id, "error",
                                          f"{FOLLOWUP_LOST} {MAX_SWEEPS} times")
                continue
            self.progress.detail(f"following attempt {attempt.id} again")
            self.books.add_sweep(attempt.id)
            self.launch.follow_again(attempt)
            out["swept"] += 1

    def _recheck(self, judge: RelevanceJudge, budget: LlmBudget,
                 out: dict) -> set[int]:
        """The gaps whose check is still deferred (their attempt stays unchecked)."""
        deferred: set[int] = set()
        for attempt in self.books.unchecked():
            self.progress.detail(f"checking gap {attempt.gap_id} again")
            check = self.check_gap(attempt.gap_id, judge, budget, attempt.id)
            out["rechecked"] += 1
            if check.get("budget_exhausted"):
                # CheckGap deferred the attempt; the stage ends here (D-b).
                raise BudgetExhausted("budget exhausted while checking gaps again")
            if check["outcome"] == "closed":
                # The diary's `gap_closed` (by `grow`) reads these.
                out["closed"].append(attempt.gap_id)
            elif check["outcome"] == "deferred":
                # CheckGap has just counted this deferral on the attempt: a
                # budget deferral raised above, and quota raises out of it.
                if deferred_out(attempt.deferrals + 1):
                    self.books.check_attempt(attempt.id, DEFERRED_OUT, check["served"],
                                             check["total"])
                    out["deferred_out"].append(attempt.gap_id)
                else:
                    deferred.add(attempt.gap_id)
        return deferred

    def _demand(self, gs: GrowthSettings, librarian: Librarian, budget: LlmBudget,
                slots: int, deferred: set[int], out: dict) -> tuple[int, bool]:
        """Returns the slots left and whether a counted (non-user) book was launched."""
        queue = self.gaps.queue()
        self.progress.set_total(len(queue))
        counted = False
        streak = 0
        for gap in queue:
            self.progress.detail(gap.label[:60])
            if waiting_for_tune(gap, gs.max_book_attempts) and not gap.tuned_after_book:
                # E-j: books are spent; only a tune on the corpus the last
                # book left can still help (or make the gap stuck).
                out["awaiting_tune"].append(gap.id)
                self.progress.advance()
                continue
            if gap.id in deferred or gap.book_attempts >= gs.max_book_attempts \
                    or self.books.has_pending(gap.id) \
                    or (gap.origin != "user" and slots == 0):
                self.progress.advance()
                continue
            try:
                outcome = self._grow_gap(gap, gs, librarian, budget, out)
            except _LibrarianFailed as failure:
                log.warning("choosing a book for gap %s failed: %s", gap.id, failure)
                out["failed"] += 1
                streak += 1
                if streak >= _MAX_FAILURES_IN_A_ROW:
                    raise AnnotatorUnavailable(
                        f"{_MAX_FAILURES_IN_A_ROW} gaps in a row failed to choose a book "
                        f"(last: gap {gap.id})") from failure.__cause__
                self.progress.advance()
                continue
            # A finder outage says nothing about the librarian: the streak stays.
            if outcome != "unsearched":
                streak = 0
            if outcome == "launched" and gap.origin != "user":
                slots -= 1
                counted = True
            self.progress.advance()
        return slots, counted

    def _grow_gap(self, gap: GapSummary, gs: GrowthSettings, librarian: Librarian,
                  budget: LlmBudget, out: dict) -> str:
        """`launched`, `no_candidate` or `unsearched` (the book search failed)."""
        questions = [q.record.question for q in self.gaps.questions(gap.id)]
        questions = questions[:MAX_QUESTIONS_PER_GAP]
        tried = self.books.tried_for_gap(gap.id)
        terms = _ask_librarian(lambda: self.choose_book.terms(librarian, budget, questions))
        found = self.choose_book.shortlist(terms, tried)
        if not found.candidates and found.failed_terms:
            # An outage, not an empty Gutendex: no attempt spent, the gap waits.
            log.warning("book search for gap %s failed for %d of %d terms",
                        gap.id, found.failed_terms, len(terms))
            out["failed"] += 1
            return "unsearched"
        choice = _ask_librarian(
            lambda: self.choose_book.pick(librarian, budget, questions, found.candidates))
        origin = book_origin_of(gap.origin)
        if choice is None:
            self._no_candidate(gap, origin, terms, out)
            return "no_candidate"
        self.launch(choice, origin, gap.id, budget.cycle_id, questions)
        out["launched"].append(choice.candidate.book_id)
        return "launched"

    def _no_candidate(self, gap: GapSummary, origin: str, terms: list[str], out: dict) -> None:
        """D-c: no candidate spends a book attempt, so the gap cannot spin
        forever; at the limit it waits for the tune stage, still open."""
        reason = (f"no candidate for terms: {', '.join(terms)}" if terms
                  else "no candidate: the librarian proposed no search terms")
        self.books.start_attempt(Attempt(gap.id, None, origin, "no_candidate", reason))
        self.gaps.add_book_attempt(gap.id)
        out["no_candidate"].append(gap.id)

    def _citation(self, librarian: Librarian, budget: LlmBudget, out: dict) -> dict:
        authors = cited_authors(self.citations.quoted_counts(),
                                self.citations.catalogue_authors(),
                                self.citations.skipped_authors())[:MAX_AUTHORS_PER_CYCLE]
        tried = 0
        for name, _quoted in authors:
            tried += 1
            self.progress.detail(f"a book by {name}")
            found = self.choose_book.shortlist([name], set(), author=name)
            if found.failed_terms and not found.candidates:
                # An outage: never a permanent skip; the author is tried next cycle.
                log.warning("book search for %s failed", name)
                out["failed"] += 1
                continue
            if found.matched == 0:
                self.citations.skip_author(concept_key(name), name, "no gutendex book")
                continue
            if not found.candidates:
                continue
            questions = [f"Quoted as {name}: {q}"
                         for q in self.citations.quotes_of(name, MAX_QUOTES_PER_AUTHOR)]
            questions = questions or [f"A work by {name}"]
            try:
                choice = _ask_librarian(
                    lambda: self.choose_book.pick(librarian, budget, questions,
                                                  found.candidates))
            except _LibrarianFailed as failure:
                log.warning("choosing a book by %s failed: %s", name, failure)
                out["failed"] += 1
                continue
            self.launch(choice, "citation", None, budget.cycle_id, questions)
            out["launched"].append(choice.candidate.book_id)
            return {"author": name, "book_id": choice.candidate.book_id}
        return {"authors_tried": tried, "book_id": None}
