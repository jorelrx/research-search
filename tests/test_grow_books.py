"""GrowBooks: stage `5/7 grow` — deferred checks, then a book by demand, by
citation, or by invented questions, within the daily limit and the budget."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime

import pytest

from application.growth.budget import LlmBudget
from application.growth.check_gap import CheckGap
from application.growth.choose_book import ChooseBook
from application.growth.grow_books import MAX_AUTHORS_PER_CYCLE, MAX_SWEEPS, GrowBooks
from domain.growth.books import Attempt
from domain.growth.budget import BudgetExhausted
from domain.growth.diary import GrowthEvent, stage_events
from domain.growth.gaps import GapQuestion, GapSummary
from domain.growth.records import SearchRecord
from domain.growth.settings import GrowthSettings
from shared.exceptions import AnnotatorUnavailable, JobCancelled

TODAY = date(2026, 11, 28)
T0 = datetime(2026, 11, 1)


def row(book_id, author="Spinoza, Benedictus de"):
    return {"id": book_id, "title": f"t{book_id}", "authors": [{"name": author}],
            "subjects": [], "languages": ["en"], "summaries": [""],
            "formats": {"text/html": "u"}, "download_count": 100 - book_id}


def gap(gap_id, origin="demand", book_attempts=0):
    return GapSummary(gap_id, origin, "diagnosed", "missing", f"gap {gap_id}", 1, False, T0,
                      book_attempts)


class FakeGaps:
    def __init__(self, events, queue=(), questions=None):
        self.events = events
        self._queue = list(queue)
        self._questions = questions or {}
        self.states = []
        self.added = []

    def queue(self):
        return list(self._queue)

    def questions(self, gap_id):
        texts = self._questions.get(gap_id, [f"question of gap {gap_id}?"])
        return [GapQuestion(SearchRecord(question=t, params={}, hits=[], took_ms=1, status=200,
                                         id=100 + i), None) for i, t in enumerate(texts)]

    def add_book_attempt(self, gap_id):
        g = next(g for g in self._queue if g.id == gap_id)
        self._queue = [replace(x, book_attempts=x.book_attempts + 1) if x.id == gap_id else x
                       for x in self._queue]
        self.added.append(gap_id)
        return g.book_attempts + 1

    def set_state(self, gap_id, state):
        self.states.append((gap_id, state))
        if state in ("stuck", "closed"):
            self._queue = [g for g in self._queue if g.id != gap_id]


class FakeBooks:
    def __init__(self, unchecked=(), pending=(), counted_today=0, pending_counted=0,
                 orphans=(), events=None, incomplete=()):
        self._incomplete = list(incomplete)
        self._unchecked = list(unchecked)
        self._pending = set(pending)
        self._counted_today = counted_today
        self._pending_counted = pending_counted
        self._orphans = list(orphans)
        self.events = events if events is not None else []
        self.started = []
        self.counted_days = []
        self.swept, self.finished, self.checked = [], [], []

    def orphans(self):
        return list(self._orphans)

    def incomplete_books(self):
        return list(self._incomplete)

    def add_sweep(self, attempt_id):
        self.events.append(("sweep", attempt_id))
        self.swept.append(attempt_id)

    def finish_attempt(self, attempt_id, state, error=""):
        self.finished.append((attempt_id, state, error))

    def check_attempt(self, attempt_id, outcome, served, total):
        self.checked.append((attempt_id, outcome, served, total))

    def unchecked(self):
        return list(self._unchecked)

    def has_pending(self, gap_id):
        return gap_id in self._pending

    def counted_on(self, day):
        self.counted_days.append(day)
        return self._counted_today

    def pending_counted(self):
        return self._pending_counted

    tried_error: Exception | None = None

    def tried_for_gap(self, gap_id):
        if self.tried_error:
            raise self.tried_error
        return set()

    def failed_books(self):
        return set()

    def pending_books(self):
        return set()

    def start_attempt(self, a):
        self.started.append(a)
        return len(self.started)


class FakeFinder:
    """`failing`: the terms whose search raises; `"*"` makes every term fail."""

    def __init__(self, rows=None, failing=()):
        self.rows = rows or {}
        self.failing = set(failing)
        self.calls = []

    def find(self, term):
        self.calls.append(term)
        if term in self.failing or "*" in self.failing:
            raise ConnectionError("gutendex unreachable")
        return list(self.rows.get(term, []))


class FakeLibrarian:
    prompt_version = "l1"
    provider = "fake"
    model = "m"

    def __init__(self, events, terms=("virtue", "ethics"), choose=None):
        self.events = events
        self._terms = list(terms)
        self._choose = choose
        self.choose_calls = []

    def terms(self, questions):
        self.events.append(("terms", tuple(questions)))
        return list(self._terms)

    def choose(self, questions, candidates):
        self.choose_calls.append((questions, [c.book_id for c in candidates]))
        if isinstance(self._choose, Exception):
            raise self._choose
        return (self._choose or candidates[0].book_id), "best fit"


class FakeLaunch:
    def __init__(self, events=None):
        self.calls = []
        self.followed = []
        self.resumed = []
        # Attempt ids whose followup quota stopped; resuming one succeeds once.
        self.quota_stopped: set[int] = set()
        self.events = events if events is not None else []

    def resume_followup(self, attempt):
        if attempt.id not in self.quota_stopped:
            return False
        self.quota_stopped.discard(attempt.id)
        self.events.append(("resume followup", attempt.id))
        self.resumed.append(attempt.id)
        return True

    def follow_again(self, attempt):
        self.events.append(("follow again", attempt.id))
        self.followed.append(attempt.id)
        return f"f{len(self.followed)}"

    def __call__(self, choice, origin, gap_id, cycle_id, questions, chain=0):
        self.calls.append((choice.candidate.book_id, origin, gap_id, cycle_id, list(questions)))
        return len(self.calls)


class FakeCheckGap(CheckGap):
    """The rerun is faked."""

    def __init__(self, gaps, events, outcome="open"):
        super().__init__(gaps, None, None, None, None, None)
        self.events = events
        self.outcome = outcome
        self.calls = []

    def __call__(self, gap_id, judge, budget, attempt_id):
        self.events.append(("check", gap_id))
        self.calls.append((gap_id, judge, budget.cycle_id, attempt_id))
        if self.outcome == "deferred: budget":
            return {"outcome": "deferred", "served": 0, "total": 1, "judged": 0,
                    "budget_exhausted": True}
        return {"outcome": self.outcome, "served": 0, "total": 1, "judged": 1}


class FakeCitations:
    def __init__(self, quoted=None, catalogue=(), skipped=(), quotes=None):
        self.quoted = quoted or {}
        self.catalogue = set(catalogue)
        self.skipped = set(skipped)
        self.quotes = quotes or {}
        self.skips = []
        self.consulted = False

    def quoted_counts(self):
        self.consulted = True
        return dict(self.quoted)

    def catalogue_authors(self):
        return set(self.catalogue)

    def skipped_authors(self):
        return set(self.skipped)

    def quotes_of(self, name, limit):
        return list(self.quotes.get(name, []))[:limit]

    def skip_author(self, key, name, reason):
        self.skips.append((key, name, reason))


class FakeInvent:
    def __init__(self, raises=None):
        self.raises = raises
        self.calls = []

    def __call__(self, inventor, judge, budget, count, min_score):
        self.calls.append((inventor, judge, budget.cycle_id, count, min_score))
        if self.raises:
            raise self.raises
        return {"invented": count, "unserved": 1, "created": 1, "assigned": 0}


class FakeLedger:
    def __init__(self, last_invented=0):
        self._last = last_invented
        self.used = 0
        self.set_to = []

    def llm_used(self, cycle_id):
        return self.used

    def add_llm_call(self, cycle_id, role):
        self.used += 1

    def last_invented(self):
        return self._last

    def set_last_invented(self, cycle):
        self.set_to.append(cycle)


class World:
    def __init__(self, *, queue=(), questions=None, rows=None, unchecked=(), pending=(),
                 counted_today=0, pending_counted=0, citations=None, last_invented=10,
                 librarian_choose=None, librarian_terms=("virtue", "ethics"),
                 check_outcome="open", invent_raises=None, failing=(), orphans=(),
                 incomplete=()):
        self.events: list = []
        self.gaps = FakeGaps(self.events, queue, questions)
        self.books = FakeBooks(unchecked, pending, counted_today, pending_counted, orphans,
                               self.events, incomplete)
        self.finder = FakeFinder(rows if rows is not None else {"virtue": [row(11)]}, failing)
        self.choose_book = ChooseBook(self.finder, lambda: [], self.books)
        self.launch = FakeLaunch(self.events)
        self.check_gap = FakeCheckGap(self.gaps, self.events, check_outcome)
        self.citations = citations or FakeCitations()
        self.invent = FakeInvent(invent_raises)
        self.ledger = FakeLedger(last_invented)
        self.librarian = FakeLibrarian(self.events, librarian_terms, librarian_choose)
        self.inventor = object()
        self.judge = object()

    def grow(self, gs=None, cycle_number=10, limit=50):
        grow = GrowBooks(self.gaps, self.books, self.choose_book, self.launch, self.check_gap,
                         self.citations, self.invent, self.ledger, lambda: TODAY)
        self.budget = LlmBudget(self.ledger, "c", limit)
        return grow(gs or GrowthSettings(), self.librarian, self.inventor, self.judge,
                    self.budget, cycle_number)


def test_a_missing_gap_gets_a_book_within_the_daily_limit() -> None:
    questions = [f"q{i}?" for i in range(7)]
    w = World(queue=[gap(4)], questions={4: questions})
    out = w.grow(GrowthSettings(daily_limit=1))

    assert out["launched"] == [11]
    # At most five questions of the gap go to the librarian and with the attempt.
    assert w.launch.calls == [(11, "demand", 4, "c", questions[:5])]
    assert ("terms", tuple(questions[:5])) in w.events
    assert w.books.counted_days == [TODAY]
    assert out["no_candidate"] == [] and out["failed"] == 0


def test_pending_growth_ingests_count_against_the_daily_limit() -> None:
    w = World(queue=[gap(4)], pending_counted=1)
    out = w.grow(GrowthSettings(daily_limit=1))

    assert out["launched"] == [] and w.launch.calls == []
    assert not any(e[0] == "terms" for e in w.events)
    # No slot left: no book by citation either.
    assert w.citations.consulted is False and out["citation"] is None


def test_a_user_gap_ignores_the_daily_limit() -> None:
    w = World(queue=[gap(5, origin="user"), gap(4)], counted_today=1)
    out = w.grow(GrowthSettings(daily_limit=1))

    assert w.launch.calls == [(11, "user", 5, "c", ["question of gap 5?"])]
    assert out["launched"] == [11]
    assert w.citations.consulted is False


def test_a_user_gap_spends_no_slot() -> None:
    w = World(queue=[gap(5, origin="user"), gap(4)], counted_today=1)
    out = w.grow(GrowthSettings(daily_limit=2))

    # One slot left after today's book; the user's book does not take it.
    assert [(c[1], c[2]) for c in w.launch.calls] == [("user", 5), ("demand", 4)]
    assert out["launched"] == [11, 11]


def test_a_gap_whose_last_book_attempt_finds_no_candidate_stays_open() -> None:
    # Even tuned before: that tune ran before this last attempt, so stage 6
    # decides after a tune on the final corpus (final review, finding 3).
    tuned = replace(gap(4, book_attempts=2), tune_attempts=1, tuned_after_book=True)
    w = World(queue=[tuned], rows={})
    out = w.grow(GrowthSettings(max_book_attempts=3))

    assert w.launch.calls == []
    assert w.books.started == [Attempt(4, None, "demand", "no_candidate",
                                       "no candidate for terms: virtue, ethics")]
    assert w.gaps.added == [4] and out["no_candidate"] == [4]
    assert w.gaps.states == []


def test_a_gap_waiting_for_its_tune_gets_no_book() -> None:
    w = World(queue=[gap(4, book_attempts=3)])
    out = w.grow(GrowthSettings(max_book_attempts=3))

    assert w.launch.calls == [] and w.books.started == []
    assert not any(e[0] == "terms" for e in w.events)
    assert out["awaiting_tune"] == [4]


def test_a_gap_tuned_after_its_last_book_is_not_listed_as_awaiting_its_tune() -> None:
    w = World(queue=[replace(gap(4, book_attempts=3), tune_attempts=1,
                             tuned_after_book=True)])
    out = w.grow(GrowthSettings(max_book_attempts=3))

    assert w.launch.calls == [] and out["awaiting_tune"] == []


def test_a_gap_tuned_only_before_its_last_book_still_awaits_its_tune() -> None:
    w = World(queue=[replace(gap(4, book_attempts=3), tune_attempts=2)])
    out = w.grow(GrowthSettings(max_book_attempts=3))

    assert w.launch.calls == [] and out["awaiting_tune"] == [4]


def test_a_librarian_with_no_terms_is_recorded_as_such() -> None:
    # l1 may answer [] (nothing in the public domain answers the question);
    # measured 2026-11-30, the attempt read "no candidate for terms: ".
    w = World(queue=[gap(4, book_attempts=0)], rows={}, librarian_terms=())
    out = w.grow(GrowthSettings(max_book_attempts=3))

    assert w.books.started == [Attempt(4, None, "demand", "no_candidate",
                                       "no candidate: the librarian proposed no search terms")]
    assert out["no_candidate"] == [4]


def test_a_gap_without_candidates_below_the_attempt_limit_stays_open() -> None:
    w = World(queue=[gap(4, book_attempts=0)], rows={})
    out = w.grow(GrowthSettings(max_book_attempts=3))

    assert out["no_candidate"] == [4]
    assert w.gaps.states == []


def test_a_gap_with_a_live_ingest_is_not_chosen_again() -> None:
    w = World(queue=[gap(4), gap(6)], pending={4},
              questions={6: ["what of six?"]}, rows={"virtue": [row(11)]})
    out = w.grow(GrowthSettings(daily_limit=2))

    assert [c[2] for c in w.launch.calls] == [6]
    assert [e for e in w.events if e[0] == "terms"] == [("terms", ("what of six?",))]
    assert w.books.started == [] and w.gaps.added == []
    assert out["launched"] == [11]


def test_a_librarian_error_skips_the_gap_and_ingests_nothing() -> None:
    w = World(queue=[gap(4)], rows={"virtue": [row(11), row(12)]},
              librarian_choose=ValueError("librarian chose a book that was not offered: 99"))
    out = w.grow()

    assert w.librarian.choose_calls  # the error came from choosing
    assert out["failed"] == 1
    assert w.launch.calls == [] and out["launched"] == []
    # Not "no candidate": the gap spends no attempt and waits for the next cycle.
    assert w.books.started == [] and w.gaps.added == [] and out["no_candidate"] == []


def test_three_gaps_in_a_row_failing_with_the_librarian_stop_the_stage() -> None:
    w = World(queue=[gap(4), gap(5), gap(6), gap(7)],
              rows={"virtue": [row(11), row(12)]},
              librarian_choose=ValueError("malformed"))
    with pytest.raises(AnnotatorUnavailable):
        w.grow(GrowthSettings(daily_limit=5))
    assert len(w.librarian.choose_calls) == 3 and w.launch.calls == []


def test_without_demand_the_most_quoted_missing_author_gives_the_book() -> None:
    citations = FakeCitations(
        quoted={"Jonathan Edwards": 236, "Hermann von Helmholtz": 87},
        quotes={"Jonathan Edwards": ["the will is as the greatest apparent good"]})
    w = World(citations=citations, rows={"Jonathan Edwards": [
        row(21, author="Edwards, Jonathan"), row(22, author="Mill, John Stuart")]})
    out = w.grow()

    assert w.launch.calls == [(21, "citation", None, "c", [
        "Quoted as Jonathan Edwards: the will is as the greatest apparent good"])]
    assert out["citation"] == {"author": "Jonathan Edwards", "book_id": 21}
    assert out["launched"] == [21]
    # The first author with a book ends the step.
    assert w.finder.calls == ["Jonathan Edwards"]


def test_an_author_without_quotes_gets_a_generic_question() -> None:
    w = World(citations=FakeCitations(quoted={"Jonathan Edwards": 3}),
              rows={"Jonathan Edwards": [row(21, author="Edwards, Jonathan")]})
    w.grow()
    assert w.launch.calls == [(21, "citation", None, "c", ["A work by Jonathan Edwards"])]


def test_an_author_gutendex_does_not_know_is_skipped_for_good() -> None:
    citations = FakeCitations(quoted={"Jonathan Edwards": 236, "Hermann von Helmholtz": 87})
    w = World(citations=citations, rows={
        "Jonathan Edwards": [row(22, author="Mill, John Stuart")],
        "Hermann von Helmholtz": [row(31, author="Helmholtz, Hermann von")]})
    out = w.grow()

    assert citations.skips == [("jonathan edwards", "Jonathan Edwards", "no gutendex book")]
    assert out["citation"] == {"author": "Hermann von Helmholtz", "book_id": 31}


def test_citations_try_at_most_five_authors() -> None:
    names = [f"Author Number{i}" for i in range(8)]
    citations = FakeCitations(quoted={n: 100 - i for i, n in enumerate(names)})
    w = World(citations=citations, rows={})
    out = w.grow()

    assert MAX_AUTHORS_PER_CYCLE == 5
    assert w.finder.calls == names[:5]
    assert out["citation"] == {"authors_tried": 5, "book_id": None}
    assert w.launch.calls == []


def test_the_inventor_runs_when_citations_give_nothing() -> None:
    # Its turn has not come (last_invented == cycle_number), but citations gave no book.
    w = World(citations=FakeCitations(), last_invented=10)
    gs = GrowthSettings(invent_count=4, invent_every=3, gap_merge_score=0.77)
    out = w.grow(gs, cycle_number=10)

    assert out["citation"] == {"authors_tried": 0, "book_id": None}
    assert w.invent.calls == [(w.inventor, w.judge, "c", 4, 0.77)]
    assert w.ledger.set_to == [10]
    assert out["invented"] == {"invented": 4, "unserved": 1, "created": 1, "assigned": 0}


def test_the_inventor_waits_for_its_turn_when_a_citation_gave_a_book() -> None:
    w = World(citations=FakeCitations(quoted={"Jonathan Edwards": 3}),
              rows={"Jonathan Edwards": [row(21, author="Edwards, Jonathan")]},
              last_invented=9)
    out = w.grow(GrowthSettings(invent_every=3), cycle_number=10)

    assert out["launched"] == [21]
    assert w.invent.calls == [] and w.ledger.set_to == [] and out["invented"] is None


@pytest.mark.parametrize("cycle_number, runs", [(7, True), (6, False)])
def test_the_inventor_runs_every_invent_every_cycles(cycle_number, runs) -> None:
    w = World(queue=[gap(4)], last_invented=4)
    out = w.grow(GrowthSettings(daily_limit=1, invent_every=3), cycle_number=cycle_number)

    # The demand gap took the slot, so the citation step is skipped.
    assert out["launched"] == [11] and out["citation"] is None
    assert w.citations.consulted is False
    assert (len(w.invent.calls) == 1) is runs
    assert w.ledger.set_to == ([cycle_number] if runs else [])


def test_no_inventor_when_invent_count_is_zero() -> None:
    w = World(last_invented=0)
    out = w.grow(GrowthSettings(invent_count=0), cycle_number=10)
    assert w.invent.calls == [] and out["invented"] is None


def test_a_deferred_check_is_redone_by_the_next_cycle() -> None:
    deferred = Attempt(4, 11, "demand", "completed", id=9)
    tuned = replace(gap(4, book_attempts=3), tune_attempts=1, tuned_after_book=True)
    w = World(queue=[tuned, gap(6)], unchecked=[deferred], check_outcome="open")
    out = w.grow(GrowthSettings(max_book_attempts=3))

    assert w.check_gap.calls == [(4, w.judge, "c", 9)]
    # The check comes before any book is chosen.
    assert w.events[0] == ("check", 4)
    assert any(e[0] == "terms" for e in w.events[1:])
    # Still open with its attempts spent (the followup counted them): it
    # stays open, gets no book, and the tune stage decides it.
    assert w.gaps.states == []
    assert out["rechecked"] == 1
    assert [c[2] for c in w.launch.calls] == [6]


def test_a_deferred_check_of_a_gap_out_of_the_queue_changes_no_state() -> None:
    w = World(unchecked=[Attempt(8, 11, "demand", "completed", id=9)], check_outcome="open")
    out = w.grow()
    assert out["rechecked"] == 1
    assert w.gaps.states == []


def test_the_budget_running_out_ends_the_stage_with_what_was_done() -> None:
    w = World(queue=[gap(4), gap(6)])
    # One call: the first gap's terms (its single candidate needs no choose);
    # the second gap's terms find the budget spent.
    out = w.grow(GrowthSettings(daily_limit=2), limit=1)

    assert out["budget_exhausted"] is True
    assert out["launched"] == [11] and [c[2] for c in w.launch.calls] == [4]
    assert w.citations.consulted is False and w.invent.calls == []
    assert w.gaps.added == []


def test_the_budget_running_out_in_the_inventor_keeps_its_turn() -> None:
    w = World(last_invented=0, invent_raises=BudgetExhausted("spent"))
    out = w.grow(cycle_number=10)

    assert out["budget_exhausted"] is True
    assert len(w.invent.calls) == 1 and w.ledger.set_to == []


def test_a_broken_inventor_is_recorded_and_the_cycle_goes_on() -> None:
    """A malformed reply is not quota: the stage keeps what it launched, and
    the turn is spent so a broken inventor does not retry every cycle."""
    w = World(queue=[gap(4)], last_invented=0, invent_raises=ValueError("not a JSON list"))
    out = w.grow(cycle_number=10)

    assert len(w.invent.calls) == 1
    assert out["invented"] == {"failed": "not a JSON list"}
    assert w.ledger.set_to == [10]
    assert out["launched"] == [11] and "budget_exhausted" not in out


@pytest.mark.parametrize("exc", [AnnotatorUnavailable("quota"), JobCancelled("stop")])
def test_quota_and_cancellation_in_the_inventor_rise(exc) -> None:
    w = World(last_invented=0, invent_raises=exc)
    with pytest.raises(type(exc)):
        w.grow(cycle_number=10)
    assert w.ledger.set_to == []


def test_growth_books_whose_ingestion_is_not_completed_are_listed() -> None:
    out = World(incomplete=[61, 72]).grow()
    assert out["incomplete_books"] == [61, 72]


def test_without_budget_exhaustion_there_is_no_flag() -> None:
    out = World(last_invented=10).grow(cycle_number=10)
    assert "budget_exhausted" not in out
    assert set(out) == {"swept", "resumed", "rechecked", "closed", "deferred_out", "launched",
                        "no_candidate",
                        "failed", "citation", "invented", "awaiting_tune",
                        "incomplete_books"}


# A finder outage never manufactures permanent state (review round 1).

def test_a_failed_author_search_is_not_a_permanent_skip() -> None:
    citations = FakeCitations(quoted={"Jonathan Edwards": 236, "Hermann von Helmholtz": 87})
    w = World(citations=citations, failing={"Jonathan Edwards"}, rows={
        "Hermann von Helmholtz": [row(31, author="Helmholtz, Hermann von")]})
    out = w.grow()

    assert citations.skips == []
    assert out["failed"] == 1
    # The next author is still tried; Edwards waits for the next cycle.
    assert out["citation"] == {"author": "Hermann von Helmholtz", "book_id": 31}


@pytest.mark.parametrize("failing", [{"*"}, {"virtue"}])
def test_a_failed_book_search_spends_no_attempt(failing) -> None:
    # Every term failing, or one failing while the other found nothing.
    w = World(queue=[gap(4, book_attempts=2)], rows={}, failing=failing)
    out = w.grow(GrowthSettings(max_book_attempts=3))

    assert w.books.started == [] and w.gaps.added == [] and w.gaps.states == []
    assert out["no_candidate"] == []
    assert out["failed"] == 1 and w.launch.calls == []


def test_finder_outages_do_not_count_toward_the_librarian_streak() -> None:
    w = World(queue=[gap(4), gap(5), gap(6), gap(7)], failing={"*"})
    out = w.grow(GrowthSettings(daily_limit=5))

    assert out["failed"] == 4
    assert w.books.started == [] and w.launch.calls == []


def test_a_store_error_is_not_a_librarian_failure() -> None:
    w = World(queue=[gap(4), gap(5), gap(6)])
    w.books.tried_error = RuntimeError("postgres down")
    with pytest.raises(RuntimeError, match="postgres down"):
        w.grow(GrowthSettings(daily_limit=5))
    assert not any(e[0] == "terms" for e in w.events)


def test_a_gap_whose_check_is_still_deferred_gets_no_new_book() -> None:
    """The book already ingested for it may close it once the check can run:
    a second book now would be spent on a gap that might be served."""
    w = World(queue=[gap(4), gap(6)], unchecked=[Attempt(4, 11, "demand", "completed", id=9)],
              check_outcome="deferred", questions={6: ["what of six?"]})
    out = w.grow(GrowthSettings(daily_limit=2))

    assert w.check_gap.calls == [(4, w.judge, "c", 9)]
    assert [e for e in w.events if e[0] == "terms"] == [("terms", ("what of six?",))]
    assert [c[2] for c in w.launch.calls] == [6]
    assert w.books.started == [] and w.gaps.added == []


def test_a_recheck_that_ran_out_of_budget_ends_the_stage() -> None:
    w = World(queue=[gap(6)], unchecked=[Attempt(4, 11, "demand", "completed", id=9)],
              check_outcome="deferred: budget", last_invented=0)
    out = w.grow()

    assert out["budget_exhausted"] is True and out["rechecked"] == 1
    assert not any(e[0] == "terms" for e in w.events)
    assert w.launch.calls == [] and w.invent.calls == []
    assert w.citations.consulted is False


# An attempt whose followup was lost (cancelled by hand, failed) holds no slot
# and would stay `pending` for ever: step 0 sweeps it first.

def orphan(attempt_id=7, gap_id=4, sweeps=0):
    return Attempt(gap_id, 11, "demand", "pending", id=attempt_id, cycle_id="old",
                   ingest_job_id="i7", followup_job_id="f7", sweeps=sweeps)


def test_an_orphan_attempt_gets_its_followup_again_before_any_check() -> None:
    w = World(queue=[gap(6)], orphans=[orphan()],
              unchecked=[Attempt(4, 12, "demand", "completed", id=9)])
    out = w.grow()

    assert w.launch.followed == [7] and w.books.swept == [7]
    # Counted before the enqueue, so a crash in between still spends a sweep.
    order = [w.events.index(e) for e in (("sweep", 7), ("follow again", 7), ("check", 4))]
    assert order == sorted(order)
    assert out["swept"] == 1
    assert w.books.finished == []


def test_a_quota_stopped_followup_is_resumed_without_spending_a_sweep() -> None:
    w = World(orphans=[orphan(sweeps=MAX_SWEEPS)])
    w.launch.quota_stopped.add(7)
    out = w.grow()

    assert w.launch.resumed == [7]
    assert w.launch.followed == [] and w.books.swept == [] and w.books.finished == []
    assert out["resumed"] == 1 and out["swept"] == 0


def test_a_followup_already_resumed_by_someone_else_is_left_alone() -> None:
    w = World(orphans=[orphan()])      # resume_followup returns False
    out = w.grow()

    # Not quota-stopped (or resumed first): the ordinary sweep rules apply.
    assert w.launch.resumed == [] and out["resumed"] == 0


def test_an_orphan_swept_three_times_ends_as_an_error() -> None:
    w = World(orphans=[orphan(sweeps=MAX_SWEEPS)])
    out = w.grow()

    assert MAX_SWEEPS == 3
    assert w.launch.followed == [] and w.books.swept == []
    assert w.books.finished == [(7, "error", "followup lost 3 times")]
    assert out["swept"] == 0


def test_a_check_deferred_for_the_third_time_no_longer_holds_its_gap() -> None:
    """Twice deferred already (the followup's check, one recheck): the third
    deferral takes the attempt out of `unchecked()` and the gap may get a book."""
    w = World(queue=[gap(4)], check_outcome="deferred",
              unchecked=[Attempt(4, 11, "demand", "completed", id=9, deferrals=2)])
    out = w.grow(GrowthSettings(daily_limit=1))

    assert w.books.checked == [(9, "deferred_out", 0, 1)]
    assert [c[2] for c in w.launch.calls] == [4]
    assert out["deferred_out"] == [4]


def test_a_check_deferred_for_the_second_time_still_holds_its_gap() -> None:
    w = World(queue=[gap(4)], check_outcome="deferred",
              unchecked=[Attempt(4, 11, "demand", "completed", id=9, deferrals=1)])
    out = w.grow(GrowthSettings(daily_limit=1))

    assert w.books.checked == [] and w.launch.calls == []
    assert out["deferred_out"] == []


@pytest.mark.parametrize("sweeps", [1, 2])
def test_an_orphan_below_the_sweep_limit_is_followed_again(sweeps) -> None:
    w = World(orphans=[orphan(sweeps=sweeps)])
    out = w.grow()

    assert w.launch.followed == [7] and w.books.swept == [7]
    assert w.books.finished == [] and out["swept"] == 1


def test_a_gap_at_its_book_limit_gets_no_book() -> None:
    """It waits for a real check, a settle, or the tune: never a book past the max."""
    w = World(queue=[gap(4, book_attempts=3), gap(6)], questions={6: ["what of six?"]})
    out = w.grow(GrowthSettings(daily_limit=2, max_book_attempts=3))

    assert [c[2] for c in w.launch.calls] == [6]
    assert [e for e in w.events if e[0] == "terms"] == [("terms", ("what of six?",))]
    assert w.books.started == [] and out["no_candidate"] == []
    assert out["awaiting_tune"] == [4]


def test_a_rechecked_gap_at_its_limit_without_a_tune_is_not_stuck() -> None:
    w = World(queue=[gap(4, book_attempts=3)], check_outcome="open",
              unchecked=[Attempt(4, 11, "demand", "completed", id=9)])
    out = w.grow(GrowthSettings(max_book_attempts=3))

    assert w.gaps.states == []
    assert out["awaiting_tune"] == [4]


def test_deferred_out_does_not_release_a_gap_at_its_book_limit() -> None:
    w = World(queue=[gap(4, book_attempts=3)], check_outcome="deferred",
              unchecked=[Attempt(4, 11, "demand", "completed", id=9, deferrals=2)])
    out = w.grow(GrowthSettings(daily_limit=1, max_book_attempts=3))

    assert w.books.checked == [(9, "deferred_out", 0, 1)]
    assert out["deferred_out"] == [4]
    assert w.launch.calls == []


def test_the_recheck_reports_the_gaps_it_closed() -> None:
    w = World(unchecked=[Attempt(4, 11, "demand", "completed", id=9)], check_outcome="closed")
    out = w.grow()
    assert out["closed"] == [4] and out["rechecked"] == 1
    # The diary reads them off the stage result.
    assert stage_events("grow", out) == [GrowthEvent("gap_closed", gap_id=4,
                                                     data={"by": "grow"})]


@pytest.mark.parametrize("outcome", ["open", "deferred"])
def test_a_recheck_that_does_not_close_reports_no_closed_gap(outcome) -> None:
    w = World(unchecked=[Attempt(4, 11, "demand", "completed", id=9)], check_outcome=outcome)
    assert w.grow()["closed"] == []


@pytest.mark.parametrize("exc", [AnnotatorUnavailable("quota"), JobCancelled("stop")])
def test_a_stage_stopped_after_a_recheck_closed_a_gap_carries_it_as_the_partial(exc) -> None:
    w = World(unchecked=[Attempt(4, 11, "demand", "completed", id=9)], check_outcome="closed",
              last_invented=0, invent_raises=exc)
    with pytest.raises(type(exc)) as raised:
        w.grow(cycle_number=10)
    assert raised.value.partial["closed"] == [4]
    assert stage_events("grow", raised.value.partial) == [
        GrowthEvent("gap_closed", gap_id=4, data={"by": "grow"})]
