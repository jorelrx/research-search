"""GrowthFollowup: read how a growth ingest ended and act on it."""
from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from application.growth.choose_book import ChooseBook
from application.growth.followup import MAX_CHAIN, MAX_FOLLOWUP_WAITS, STAGES, GrowthFollowup
from application.growth.launch_ingest import LaunchIngest
from domain.growth.books import INGEST_QUOTA, Attempt, Candidate, ingest_failure
from domain.growth.diary import followup_events
from domain.growth.settings import GrowthSettings
from domain.jobs.job import Job
from shared.contracts.progress import NullProgress
from shared.exceptions import AnnotatorUnavailable, JobCancelled

TODAY = date(2026, 11, 28)
QUESTIONS = ("what is virtue?", "is virtue taught?")
# What the worker stores for an `InsufficientCoverage`: the book is the cause.
COVERAGE = 'coverage 40.0% below 90%. Send {"allow_low_coverage": true} to ingest it anyway.'


def cand(book_id):
    return Candidate(book_id, f"t{book_id}", (), (), (), "", 0)


def attempt(origin="demand", gap_id=4, book_id=11, preexisting=False):
    return Attempt(gap_id, book_id, origin, "pending", "why",
                   (cand(11), cand(12), cand(13)), QUESTIONS, "c", id=1,
                   ingest_job_id="ing", followup_job_id="fol", preexisting=preexisting)


class FakeJobs:
    def __init__(self, job=None, queued_mind=False):
        self.job = job
        self.queued_mind = queued_mind
        self.enqueued = []

    def get(self, job_id):
        assert job_id == "ing"
        return self.job

    def enqueue(self, kind, book_id, params):
        self.enqueued.append((kind, book_id, params))
        return f"j{len(self.enqueued)}"

    def list_jobs(self, limit=50, *, state=None, kind=None, book_id=None):
        assert (state, kind) == ("queued", "growth_mind")
        return [Job("m0", "growth_mind", "queued")] if self.queued_mind else []


class FakeBooks:
    def __init__(self, attempt=None, tried=(11,), crash_on_finish=False):
        self._attempt = attempt
        self._tried = set(tried)
        self.crash_on_finish = crash_on_finish
        self.finished, self.recorded, self.attached, self.started = [], [], [], []

    def attempt(self, attempt_id):
        return self._attempt

    def finish_attempt(self, attempt_id, state, error=""):
        if self.crash_on_finish:
            self.crash_on_finish = False
            raise RuntimeError("restart")
        self.finished.append((attempt_id, state, error))
        if self._attempt is not None:
            self._attempt = replace(self._attempt, state=state, error=error)

    def record_book(self, *args):
        self.recorded.append(args)

    def attach_jobs(self, attempt_id, ingest_job_id="", followup_job_id=""):
        self.attached.append((attempt_id, ingest_job_id, followup_job_id))

    def tried_for_gap(self, gap_id):
        return set(self._tried)

    def failed_books(self):
        return set()

    def pending_books(self):
        return set()

    def start_attempt(self, a):
        self.started.append(a)
        return 2


class FakeGaps:
    """Counts an attempt once, as `GapRepository.add_book_attempt` does when
    given the attempt; `calls` keeps every call."""

    def __init__(self, attempts=1):
        self.attempts = attempts
        self.added, self.calls, self.states = [], [], []

    def add_book_attempt(self, gap_id, attempt_id=None):
        self.calls.append((gap_id, attempt_id))
        if attempt_id is None or (gap_id, attempt_id) not in self.calls[:-1]:
            self.added.append(gap_id)
        return self.attempts

    def set_state(self, gap_id, state):
        self.states.append((gap_id, state))


class FakeCheckGap:
    def __init__(self, outcome="closed"):
        self.outcome = outcome
        self.calls = []

    def __call__(self, gap_id, judge, budget, attempt_id):
        self.calls.append((gap_id, judge, budget.cycle_id, budget.limit, attempt_id))
        return {"outcome": self.outcome, "served": 0, "total": 3, "judged": 0}


class FakeSettings:
    def get(self):
        return GrowthSettings(max_llm_calls=7, max_book_attempts=3)


class FakeLedger:
    def __init__(self, used=0):
        self.used = used

    def llm_used(self, cycle_id):
        return self.used

    def add_llm_call(self, cycle_id, role):
        self.used += 1


class FakeLibrarian:
    def __init__(self, pick=12):
        self.pick = pick
        self.calls = []

    def choose(self, questions, candidates):
        self.calls.append((questions, [c.book_id for c in candidates]))
        return self.pick, "best fit"


class RecordingProgress(NullProgress):
    def __init__(self):
        self.calls = []

    def plan(self, labels):
        self.calls.append(("plan", list(labels)))

    def begin_stage(self, label, total=None):
        self.calls.append(("begin", label))

    def end_stage(self, summary=""):
        self.calls.append(("end",))


JUDGE = object()


def followup(job, books, gaps=None, check=None, librarian=None, ledger=None,
             jobs=None, progress=None, generate_gold=None):
    jobs = jobs or FakeJobs(job)
    librarian = librarian or FakeLibrarian()
    use_case = GrowthFollowup(
        jobs=jobs, books=books, gaps=gaps or FakeGaps(), check_gap=check or FakeCheckGap(),
        choose_book=ChooseBook(finder=None, ingested=lambda: [], books=books),
        launch=LaunchIngest(jobs, books, ingested=lambda book_id: False),
        settings=FakeSettings(),
        ledger=ledger or FakeLedger(), judge_factory=lambda gs: JUDGE,
        librarian_factory=lambda gs: librarian, today=lambda: TODAY,
        generate_gold=generate_gold, progress=progress or NullProgress())
    return use_case, jobs


def params(**overrides):
    return {"ingest_job_id": "ing", "attempt_id": 1, "cycle_id": "c", "waits": 0,
            "chain": 0, **overrides}


def ingest(state, result=None, error=""):
    return Job("ing", "ingest", state, book_id=11, result=result, error=error)


def test_a_completed_ingest_records_the_book_and_checks_the_gap():
    books, gaps, check = FakeBooks(attempt()), FakeGaps(attempts=1), FakeCheckGap("closed")
    use_case, jobs = followup(ingest("completed", {"annotation": "deferred"}), books, gaps, check)

    out = use_case(params())

    assert books.finished == [(1, "completed", "")]
    assert books.recorded == [(11, "demand", 4, 1, TODAY, "pending")]
    assert gaps.added == [4]
    assert check.calls == [(4, JUDGE, "c", 7, 1)]
    assert out["check"]["outcome"] == "closed"
    assert jobs.enqueued == []


def test_a_third_book_that_does_not_close_its_gap_leaves_it_open_for_the_tune():
    # Final review, finding 3: stuck only after a tune on the final corpus,
    # which the tune stage decides.
    books, gaps, check = FakeBooks(attempt()), FakeGaps(attempts=3), FakeCheckGap("open")
    use_case, _ = followup(ingest("completed", {}), books, gaps, check)

    out = use_case(params())

    assert gaps.added == [4] and gaps.states == []
    assert out["check"]["outcome"] == "open" and "gap" not in out


def test_a_user_book_annotated_on_ingest_starts_annotated():
    books = FakeBooks(attempt(origin="user", gap_id=None))
    check = FakeCheckGap()
    use_case, _ = followup(ingest("completed", {"annotation": {"claims": 5}}), books, check=check)

    use_case(params())

    assert books.recorded == [(11, "user", None, 1, TODAY, "annotated")]
    assert check.calls == []                         # no gap to check


def test_a_user_book_with_failed_fragments_starts_pending():
    """Same rule as GrowMind: failed fragments leave the book `pending`, so
    the mind job annotates what is left."""
    books = FakeBooks(attempt(origin="user", gap_id=None))
    use_case, _ = followup(ingest("completed", {"annotation": {"claims": 5, "failed": 2}}),
                           books)

    use_case(params())

    assert books.recorded[0][-1] == "pending"


def test_a_user_book_whose_annotation_failed_starts_pending():
    books = FakeBooks(attempt(origin="user"))
    use_case, _ = followup(ingest("completed", {"annotation": "failed: quota"}), books)

    use_case(params())

    assert books.recorded[0][-1] == "pending"


def test_a_completed_growth_book_gets_its_gold_before_the_check():
    order = []

    class OrderedCheck(FakeCheckGap):
        def __call__(self, gap_id, *args):
            order.append(f"check {gap_id}")
            return super().__call__(gap_id, *args)

    books, check = FakeBooks(attempt()), OrderedCheck("closed")

    def gold(book_id):
        order.append(f"gold {book_id} (attempt finished: {bool(books.finished)})")
        return {"book_id": book_id, "added": 3, "path": "p"}

    use_case, _ = followup(ingest("completed", {}), books, check=check, generate_gold=gold)

    out = use_case(params())

    # Before `finish_attempt`: a restart in between generates it again
    # (idempotent) instead of leaving the book without gold.
    assert order == ["gold 11 (attempt finished: False)", "check 4"]
    assert books.finished == [(1, "completed", "")]
    assert out["gold"] == {"book_id": 11, "added": 3, "path": "p"}


def test_a_gold_failure_is_logged_and_the_gap_is_still_checked(caplog):
    check = FakeCheckGap("closed")

    def gold(book_id):
        raise RuntimeError("gold boom")

    use_case, _ = followup(ingest("completed", {}), FakeBooks(attempt()), check=check,
                           generate_gold=gold)

    with caplog.at_level("WARNING"):
        out = use_case(params())

    assert out["gold"] == {"error": "gold boom"}
    assert len(check.calls) == 1
    assert "gold boom" in caplog.text


def test_a_skipped_ingest_generates_no_gold():
    calls = []
    use_case, _ = followup(ingest("completed", {"skipped": True}),
                           FakeBooks(attempt(preexisting=True)), check=FakeCheckGap("open"),
                           generate_gold=lambda book_id: calls.append(book_id))

    out = use_case(params())

    assert calls == [] and "gold" not in out


def test_a_skipped_ingest_is_not_counted_as_growth():
    books, gaps, check = FakeBooks(attempt(preexisting=True)), FakeGaps(), FakeCheckGap("open")
    use_case, _ = followup(ingest("completed", {"skipped": True}), books, gaps, check)

    use_case(params())

    assert books.finished == [(1, "completed", "already in the acervo")]
    assert books.recorded == []
    assert gaps.added == []
    assert check.calls == [(4, JUDGE, "c", 7, 1)]
    assert gaps.states == []                         # no attempt was spent


def test_a_skip_of_a_book_absent_at_launch_is_this_ingest_after_a_restart():
    """A restart during stage 6 or 7 requeues an ingest whose book is already
    `completed` (marked before the graph): the rerun skips, and the book is
    still the one this growth ingest brought in."""
    books, gaps, check = FakeBooks(attempt()), FakeGaps(attempts=3), FakeCheckGap("open")
    use_case, _ = followup(ingest("completed", {"skipped": True}), books, gaps, check)

    out = use_case(params())

    assert books.finished == [(1, "completed", "")]
    assert books.recorded == [(11, "demand", 4, 1, TODAY, "pending")]
    assert gaps.added == [4]
    assert check.calls == [(4, JUDGE, "c", 7, 1)]
    assert gaps.states == []
    assert out["skipped"] is True


def test_a_failed_ingest_launches_the_next_candidate():
    books, check, librarian = FakeBooks(attempt()), FakeCheckGap(), FakeLibrarian(pick=12)
    ledger = FakeLedger()
    use_case, jobs = followup(ingest("failed", error=COVERAGE), books, check=check,
                              librarian=librarian, ledger=ledger)

    out = use_case(params())

    assert books.finished == [(1, "failed", COVERAGE)]
    assert librarian.calls == [(list(QUESTIONS), [12, 13])]
    assert ledger.used == 1                          # the librarian's call, from the cycle
    [launched] = books.started
    assert (launched.book_id, launched.origin, launched.gap_id, launched.cycle_id,
            launched.questions, launched.reason) == (12, "demand", 4, "c", QUESTIONS, "best fit")
    assert [(k, b) for k, b, _p in jobs.enqueued[:2]] == [("ingest", 12), ("growth_followup", 12)]
    assert jobs.enqueued[1][2]["chain"] == 1
    assert out["next"] == 2
    assert check.calls == [] and books.recorded == []


def test_a_chained_launch_queues_growth_mind_after_it():
    books = FakeBooks(attempt())
    use_case, jobs = followup(ingest("failed", error=COVERAGE), books)

    out = use_case(params())

    assert [k for k, _b, _p in jobs.enqueued] == ["ingest", "growth_followup", "growth_mind"]
    assert jobs.enqueued[2] == ("growth_mind", None, {"cycle_id": "c"})
    assert out["mind_job_id"] == "j3"


def test_a_queued_growth_mind_is_not_queued_twice():
    books = FakeBooks(attempt())
    jobs = FakeJobs(ingest("failed", error=COVERAGE), queued_mind=True)
    use_case, _ = followup(None, books, jobs=jobs)

    use_case(params())

    assert [k for k, _b, _p in jobs.enqueued] == ["ingest", "growth_followup"]


def test_a_failed_ingest_without_a_gap_excludes_only_its_own_book():
    books = FakeBooks(attempt(origin="user", gap_id=None), tried=())
    librarian = FakeLibrarian(pick=13)
    use_case, _ = followup(ingest("failed", error=COVERAGE), books, librarian=librarian)

    use_case(params())

    assert librarian.calls == [(list(QUESTIONS), [12, 13])]
    assert books.started[0].book_id == 13


def test_an_exhausted_budget_leaves_the_gap_for_the_next_cycle():
    books = FakeBooks(attempt())
    use_case, jobs = followup(ingest("failed", error=COVERAGE), books, ledger=FakeLedger(used=7))

    out = use_case(params())

    assert out["next"] == "budget exhausted"
    assert jobs.enqueued == [] and books.started == []


def test_a_failed_chain_stops_after_three():
    books, librarian = FakeBooks(attempt()), FakeLibrarian()
    use_case, jobs = followup(ingest("failed", error=COVERAGE), books, librarian=librarian)

    out = use_case(params(chain=MAX_CHAIN))

    assert MAX_CHAIN == 3
    assert books.finished == [(1, "failed", COVERAGE)]
    assert jobs.enqueued == [] and books.started == [] and librarian.calls == []
    assert out["next"] is None


@pytest.mark.parametrize("error", [
    "HTML unavailable:\n  https://www.gutenberg.org/x -> 503 Server Error",
    "connection to server at \"localhost\" failed: Connection refused",
])
def test_a_transient_ingest_failure_is_an_error_and_chains_nothing(error):
    """Not the book's fault: the book is not excluded for good, no candidate
    is burnt during the outage, and the gap waits for the next cycle."""
    books, check, librarian = FakeBooks(attempt()), FakeCheckGap(), FakeLibrarian()
    gaps, ledger = FakeGaps(), FakeLedger()
    use_case, jobs = followup(ingest("failed", error=error), books, gaps, check,
                              librarian=librarian, ledger=ledger)

    out = use_case(params())

    assert books.finished == [(1, "error", error)]
    assert jobs.enqueued == [] and books.started == [] and librarian.calls == []
    assert ledger.used == 0 and gaps.added == [] and check.calls == []
    assert out["next"] is None


def test_a_cancelled_ingest_launches_nothing():
    books, check, librarian = FakeBooks(attempt()), FakeCheckGap(), FakeLibrarian()
    use_case, jobs = followup(ingest("cancelled"), books, check=check, librarian=librarian)

    use_case(params())

    # Whoever cancelled decided about this run, not about the book: transient.
    assert books.finished == [(1, "error", "ingest cancelled")]
    assert jobs.enqueued == [] and books.started == [] and librarian.calls == []
    assert check.calls == [] and books.recorded == []


def test_a_quota_stopped_ingest_ends_the_attempt_as_a_transient_error():
    books, check, librarian = FakeBooks(attempt()), FakeCheckGap(), FakeLibrarian()
    use_case, jobs = followup(ingest("quota_exhausted"), books, check=check,
                              librarian=librarian)

    use_case(params())

    assert books.finished == [(1, "error", INGEST_QUOTA)]
    assert not ingest_failure(INGEST_QUOTA)
    assert jobs.enqueued == [] and books.started == [] and librarian.calls == []
    assert check.calls == [] and books.recorded == []


@pytest.mark.parametrize("state", ["queued", "running", None])
def test_an_unfinished_ingest_requeues_the_followup_at_most_three_times(state):
    job = ingest(state) if state else None
    assert MAX_FOLLOWUP_WAITS == 3
    for waits in range(MAX_FOLLOWUP_WAITS):
        books, check = FakeBooks(attempt()), FakeCheckGap()
        use_case, jobs = followup(job, books, check=check)

        out = use_case(params(waits=waits))

        assert jobs.enqueued == [("growth_followup", 11, params(waits=waits + 1))]
        assert out == {"waiting": True, "followup_job_id": "j1"}
        assert books.attached == [(1, "", "j1")]
        assert books.finished == [] and check.calls == []

    books, check = FakeBooks(attempt()), FakeCheckGap()
    use_case, jobs = followup(job, books, check=check)
    use_case(params(waits=MAX_FOLLOWUP_WAITS))
    assert books.finished == [(1, "error", "ingest did not finish")]
    assert jobs.enqueued == [] and check.calls == [] and books.recorded == []


def test_the_followup_never_checks_a_book_whose_ingest_did_not_complete():
    for job in (ingest("failed", error=COVERAGE), ingest("cancelled"), ingest("running")):
        books, gaps, check = FakeBooks(attempt()), FakeGaps(), FakeCheckGap()
        use_case, _ = followup(job, books, gaps, check)

        use_case(params(chain=MAX_CHAIN))

        assert check.calls == [] and books.recorded == [] and gaps.added == []


@pytest.mark.parametrize("job", [ingest("completed", {}), ingest("failed", error=COVERAGE)])
def test_a_followup_run_twice_acts_once(job):
    """`requeue_running` may run a followup again after a restart: the second
    run finds the attempt no longer pending and does nothing."""
    books, gaps = FakeBooks(attempt()), FakeGaps()
    use_case, jobs = followup(job, books, gaps)

    use_case(params())
    again = use_case(params())

    assert again == {"attempt": 1, "note": "already followed"}
    assert len(books.finished) == 1
    assert gaps.added == ([4] if job.state == "completed" else [])
    assert len(books.recorded) == (1 if job.state == "completed" else 0)
    assert [k for k, _b, _p in jobs.enqueued].count("ingest") == (
        0 if job.state == "completed" else 1)


def test_a_missing_attempt_does_nothing():
    books = FakeBooks(None)
    use_case, jobs = followup(ingest("completed", {}), books)

    assert use_case(params()) == {"attempt": None}
    assert books.finished == [] and jobs.enqueued == []


def test_the_followup_owns_one_stage():
    progress = RecordingProgress()
    use_case, _ = followup(ingest("completed", {}), FakeBooks(attempt()), progress=progress)

    use_case(params())

    assert STAGES == ("1/1 follow up",)
    assert progress.calls == [("plan", ["1/1 follow up"]), ("begin", "1/1 follow up"),
                              ("end",)]


def test_a_restart_before_the_attempt_finishes_counts_the_book_once():
    """The book and the gap's attempt are written before the attempt leaves
    `pending`: a restart in between runs the followup again, which writes
    them again (the book row is ON CONFLICT DO NOTHING, the count is guarded
    by the attempt) and then finishes."""
    books, gaps = FakeBooks(attempt(), crash_on_finish=True), FakeGaps(attempts=1)
    use_case, _ = followup(ingest("completed", {}), books, gaps)

    with pytest.raises(RuntimeError, match="restart"):
        use_case(params())
    assert books.recorded == [(11, "demand", 4, 1, TODAY, "pending")]
    assert gaps.calls == [(4, 1)] and books.finished == []

    use_case(params())

    assert gaps.calls == [(4, 1), (4, 1)] and gaps.added == [4]
    assert books.finished == [(1, "completed", "")]


def test_a_completed_followup_names_its_book_and_gap():
    use_case, _ = followup(ingest("completed", {}), FakeBooks(attempt()))
    out = use_case(params())
    assert out["book_id"] == 11 and out["gap_id"] == 4


def test_a_completed_followup_without_a_gap_names_its_book():
    use_case, _ = followup(ingest("completed", {}), FakeBooks(attempt(origin="citation",
                                                                      gap_id=None)))
    out = use_case(params())
    assert out["book_id"] == 11 and out["gap_id"] is None and "check" not in out


@pytest.mark.parametrize("job, waits", [
    (ingest("failed", error=COVERAGE), 0),      # the book's own failure
    (ingest("failed", error="connection refused"), 0),
    (ingest("cancelled"), 0),
    (None, MAX_FOLLOWUP_WAITS),                 # never finished
])
def test_every_ended_followup_names_its_book_and_gap(job, waits):
    use_case, _ = followup(job, FakeBooks(attempt()))
    out = use_case(params(waits=waits))
    assert "ingest" in out
    assert out["book_id"] == 11 and out["gap_id"] == 4


class RaisingCheck(FakeCheckGap):
    def __init__(self, error):
        super().__init__()
        self.error = error

    def __call__(self, gap_id, judge, budget, attempt_id):
        super().__call__(gap_id, judge, budget, attempt_id)
        raise self.error


@pytest.mark.parametrize("error", [AnnotatorUnavailable("usage limit"), JobCancelled("stop")])
def test_quota_in_the_check_carries_the_completed_attempt_as_the_partial(error):
    """The attempt is completed before the check: the partial names it, so
    the handler writes its `ingest_finished`."""
    books = FakeBooks(attempt())
    use_case, _ = followup(ingest("completed", {}), books, check=RaisingCheck(error))
    with pytest.raises(type(error)) as raised:
        use_case(params())
    assert books.finished == [(1, "completed", "")]
    partial = raised.value.partial
    assert (partial["attempt"], partial["book_id"], partial["gap_id"], partial["ingest"]) == (
        1, 11, 4, "completed")
    assert [e.kind for e in followup_events(partial)] == ["ingest_finished"]


def test_quota_in_the_next_pick_carries_the_failed_attempt_as_the_partial():
    class QuotaLibrarian(FakeLibrarian):
        def choose(self, questions, candidates):
            raise AnnotatorUnavailable("usage limit")

    books = FakeBooks(attempt())
    use_case, _ = followup(ingest("failed", error=COVERAGE), books, librarian=QuotaLibrarian())
    with pytest.raises(AnnotatorUnavailable) as raised:
        use_case(params())
    assert books.finished == [(1, "failed", COVERAGE)]
    assert raised.value.partial["ingest"] == "failed"
    assert [e.kind for e in followup_events(raised.value.partial)] == ["ingest_finished"]
