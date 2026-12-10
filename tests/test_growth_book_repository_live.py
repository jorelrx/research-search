"""Growth book, ledger and citation repositories against the throwaway
instance (ACERVO_VERSION=0.0.98)."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from domain.growth.books import Attempt, Candidate
from domain.growth.ports import CitationSource, GrowthBooks, GrowthLedger
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.book_repository import BookRepository
from infrastructure.persistence.postgres.repositories.gap_repository import GapRepository
from infrastructure.persistence.postgres.repositories.citation_repository import (
    CitationRepository,
)
from infrastructure.persistence.postgres.repositories.growth_book_repository import (
    GrowthBookRepository,
)
from infrastructure.persistence.postgres.repositories.growth_ledger_repository import (
    GrowthLedgerRepository,
)

pytestmark = pytest.mark.live

TODAY = date.today()
CANDIDATE = Candidate(990001, "T", ("A",), (), ("en",), "", 3)


def _clean():
    with connect() as c:
        c.execute("DELETE FROM growth_book WHERE book_id >= 990000")
        c.execute("DELETE FROM growth_attempt WHERE book_id >= 990000")
        c.execute("DELETE FROM job WHERE id LIKE 'test-growth-%'")
        c.execute("DELETE FROM gap WHERE label = 'test-growth'")
        c.execute("DELETE FROM growth_llm_call WHERE cycle_id LIKE 'test-%'")
        c.execute("DELETE FROM growth_author_skip WHERE key LIKE 'test %'")


@pytest.fixture
def repos(isolated_instance):
    _clean()
    yield GrowthBookRepository()
    _clean()


@pytest.fixture
def ledger(isolated_instance):
    _clean()
    yield GrowthLedgerRepository()
    _clean()


@pytest.fixture
def citations(isolated_instance):
    _clean()
    yield CitationRepository()
    _clean()


def _gap(state: str = "open") -> int:
    with connect() as c:
        return c.execute(
            "INSERT INTO gap (label, centroid, state) VALUES ('test-growth', '{0}', %s)"
            " RETURNING id", (state,)).fetchone()[0]


def _job(job_id: str, state: str = "queued") -> str:
    with connect() as c:
        c.execute("INSERT INTO job (id, kind, state) VALUES (%s, 'test', %s)",
                  (job_id, state))
    return job_id


def _attempt(repos, gap_id, book_id, origin="demand") -> int:
    return repos.start_attempt(Attempt(gap_id, book_id, origin, cycle_id="test-c"))


def test_repositories_implement_their_ports():
    for impl, port in ((GrowthBookRepository, GrowthBooks), (GrowthLedgerRepository, GrowthLedger),
                       (CitationRepository, CitationSource)):
        missing = [m for m in vars(port) if not m.startswith("_") and not hasattr(impl, m)]
        assert missing == []


def test_an_attempt_round_trips_with_its_shortlist(repos):
    attempt_id = repos.start_attempt(Attempt(None, 990001, "citation", shortlist=(CANDIDATE,),
                                             questions=("q",), cycle_id="test-c"))
    got = repos.attempt(attempt_id)
    assert got.shortlist == (CANDIDATE,)
    assert got.questions == ("q",)
    assert got.state == "pending" and got.cycle_id == "test-c"
    assert got.preexisting is False
    assert repos.attempt(attempt_id + 10_000_000) is None


def test_an_attempt_keeps_whether_its_book_was_already_ingested(repos):
    attempt_id = repos.start_attempt(Attempt(None, 990001, "demand", cycle_id="test-c",
                                             preexisting=True))
    assert repos.attempt(attempt_id).preexisting is True


def test_attach_jobs_with_only_the_followup_keeps_the_ingest_id(repos):
    attempt_id = _attempt(repos, None, 990001)
    repos.attach_jobs(attempt_id, ingest_job_id="test-growth-i")
    repos.attach_jobs(attempt_id, followup_job_id="test-growth-f")
    got = repos.attempt(attempt_id)
    assert (got.ingest_job_id, got.followup_job_id) == ("test-growth-i", "test-growth-f")


def test_finish_attempt_records_state_and_error(repos):
    attempt_id = _attempt(repos, None, 990001)
    repos.finish_attempt(attempt_id, "failed", "boom")
    got = repos.attempt(attempt_id)
    assert (got.state, got.error) == ("failed", "boom")
    with connect() as c:
        assert c.execute("SELECT finished_at IS NOT NULL FROM growth_attempt WHERE id = %s",
                         (attempt_id,)).fetchone()[0]


def test_pending_counts_only_live_ingests_and_never_user_ones(repos):
    gap = _gap()
    a = _attempt(repos, gap, 990001)
    repos.attach_jobs(a, ingest_job_id=_job("test-growth-1"))
    user = _attempt(repos, gap, 990002, origin="user")
    repos.attach_jobs(user, ingest_job_id=_job("test-growth-2", "running"))
    assert repos.pending_counted() == 1
    assert repos.has_pending(gap) is True
    with connect() as c:
        c.execute("UPDATE job SET state = 'cancelled' WHERE id = 'test-growth-1'")
    assert repos.pending_counted() == 0
    assert repos.has_pending(gap) is True  # the user attempt is still live


def _live(repos, gap, book_id) -> bool:
    held = repos.has_pending(gap)
    assert held is (book_id in repos.pending_books())
    return held


def test_a_completed_ingest_awaiting_its_followup_still_holds_its_slot(repos):
    """Between the ingest's end and its followup the attempt is still pending:
    the daily limit and the gap must still see it."""
    gap = _gap()
    before = repos.pending_counted()
    a = _attempt(repos, gap, 990001)
    repos.attach_jobs(a, _job("test-growth-1", "completed"), _job("test-growth-f1"))
    assert repos.pending_counted() == before + 1
    assert _live(repos, gap, 990001) is True
    assert a not in [o.id for o in repos.orphans()]


@pytest.mark.parametrize("ingest", ["completed", "failed", "cancelled"])
def test_an_attempt_whose_followup_was_lost_is_an_orphan_not_live(repos, ingest):
    """Live only while the ingest or the followup is queued/running: a
    followup cancelled by hand would otherwise hold the slot for ever."""
    gap = _gap()
    before = repos.pending_counted()
    a = _attempt(repos, gap, 990001)
    repos.attach_jobs(a, _job("test-growth-1", ingest), _job("test-growth-f1", "cancelled"))
    assert repos.pending_counted() == before
    assert _live(repos, gap, 990001) is False
    [found] = [o for o in repos.orphans() if o.id == a]
    assert (found.ingest_job_id, found.followup_job_id, found.sweeps) == (
        "test-growth-1", "test-growth-f1", 0)

    repos.add_sweep(a)
    repos.attach_jobs(a, followup_job_id=_job("test-growth-f2"))
    assert repos.pending_counted() == before + 1 and _live(repos, gap, 990001) is True
    assert a not in [o.id for o in repos.orphans()]
    assert repos.attempt(a).sweeps == 1


def test_a_queued_followup_keeps_a_failed_ingest_live_until_it_runs(repos):
    gap = _gap()
    a = _attempt(repos, gap, 990001)
    repos.attach_jobs(a, _job("test-growth-1", "failed"), _job("test-growth-f1", "running"))
    assert _live(repos, gap, 990001) is True


def test_an_attempt_without_both_jobs_attached_is_no_orphan(repos):
    """`LaunchIngest` attaches both ids in one write, after both enqueues:
    before that the attempt is being launched, not lost."""
    gap = _gap()
    a = _attempt(repos, gap, 990001)
    b = _attempt(repos, gap, 990002)
    repos.attach_jobs(b, ingest_job_id=_job("test-growth-1", "completed"))
    orphans = [o.id for o in repos.orphans()]
    assert a not in orphans and b not in orphans


def test_pending_books_are_the_books_of_live_attempts_of_any_origin(repos):
    gap = _gap()
    a = _attempt(repos, gap, 990001, origin="user")
    repos.attach_jobs(a, ingest_job_id=_job("test-growth-1", "running"))
    done = _attempt(repos, gap, 990002)
    repos.attach_jobs(done, ingest_job_id=_job("test-growth-2", "completed"))
    repos.finish_attempt(done, "completed")
    assert {990001} == {b for b in repos.pending_books() if b >= 990000}


def test_a_cancelled_ingest_holds_no_slot(repos):
    gap = _gap()
    a = _attempt(repos, gap, 990001)
    repos.attach_jobs(a, ingest_job_id=_job("test-growth-1", "cancelled"))
    assert repos.has_pending(gap) is False


def test_the_daily_count_reads_completed_day_and_skips_user_books(repos):
    # The instance may hold a rehearsal's books of today: count from them.
    before = repos.counted_on(TODAY)
    repos.record_book(990001, "demand", None, None, TODAY, "pending")
    repos.record_book(990002, "user", None, None, TODAY, "annotated")
    repos.record_book(990003, "citation", None, None, TODAY - timedelta(days=1), "pending")
    repos.record_book(990001, "citation", None, None, TODAY - timedelta(days=1), "pending")
    assert repos.counted_on(TODAY) == before + 1


def _book(book_id: int, stage: str | None, status: str = "ok") -> None:
    with connect() as c:
        c.execute("INSERT INTO book (id, work_key, title) VALUES (%s, 'test', 'test-growth')",
                  (book_id,))
        if stage is not None:
            c.execute("INSERT INTO ingestion (book_id, stage, status, chunker_version, "
                      "model_version) VALUES (%s, %s, %s, 'c', 'm')", (book_id, stage, status))


@pytest.fixture
def books_rows(isolated_instance):
    def clean():
        with connect() as c:
            c.execute("DELETE FROM book WHERE id >= 990000")
    clean()
    yield
    clean()


def test_completed_ids_and_incomplete_growth_books(repos, books_rows):
    _book(990011, "completed")
    _book(990012, "vectors")
    _book(990013, "completed", "error")
    _book(990014, None)
    for book_id in (990010, 990011, 990012, 990013, 990014):
        repos.record_book(book_id, "demand", None, None, TODAY, "pending")

    completed = set(BookRepository().completed_ids())
    assert {990011} == completed & {990010, 990011, 990012, 990013, 990014}
    assert {990011, 990012, 990013, 990014} <= set(BookRepository().all_ids())
    # 990010 has no `book` row at all: its ingest never wrote the text.
    assert [b for b in repos.incomplete_books() if b >= 990000] == [
        990010, 990012, 990013, 990014]


def test_failed_and_tried_books(repos):
    gap = _gap()
    first = _attempt(repos, gap, 990001)
    _attempt(repos, gap, 990002)
    _attempt(repos, gap, None)
    repos.finish_attempt(first, "failed", "x")
    assert repos.tried_for_gap(gap) == {990001, 990002}
    assert 990001 in repos.failed_books()
    assert 990002 not in repos.failed_books()


def test_a_transient_error_excludes_the_book_neither_for_good_nor_for_the_gap(repos):
    gap = _gap()
    a = _attempt(repos, gap, 990003)
    repos.finish_attempt(a, "error", "HTML unavailable")
    assert repos.attempt(a).state == "error"
    assert 990003 not in repos.failed_books()
    assert 990003 not in repos.tried_for_gap(gap)
    assert repos.has_pending(gap) is False


def _error(repos, gap, book_id, reason, days_ago):
    a = _attempt(repos, gap, book_id)
    repos.finish_attempt(a, "error", reason)
    with connect() as c:
        c.execute("UPDATE growth_attempt SET finished_at = now() - make_interval(days => %s)"
                  " WHERE id = %s", (days_ago, a))


def test_ingest_errors_on_three_days_fail_a_book_for_every_gap(repos):
    first, second = _gap(), _gap()
    _error(repos, first, 990004, "HTML unavailable", 2)
    _error(repos, second, 990004, "HTML unavailable", 1)
    assert 990004 not in repos.failed_books()
    _error(repos, first, 990004, "HTML unavailable", 0)
    assert 990004 in repos.failed_books()


def test_errors_on_one_day_or_by_hand_never_fail_a_book(repos):
    gap = _gap()
    for _ in range(3):
        _error(repos, gap, 990005, "HTML unavailable", 0)
    for days_ago in range(3):
        _error(repos, gap, 990006, "ingest cancelled", days_ago)
    failed = repos.failed_books()
    assert 990005 not in failed and 990006 not in failed


def test_a_book_counts_once_for_its_gap_whatever_the_reruns(repos):
    """`add_book_attempt` given the attempt counts it once: a followup run
    again after a restart before the attempt finished does not count twice."""
    gap = _gap()
    a = _attempt(repos, gap, 990001)
    gaps = GapRepository()
    assert gaps.add_book_attempt(gap, a) == 1
    assert gaps.add_book_attempt(gap, a) == 1
    assert gaps.add_book_attempt(gap) == 2


def _minds() -> dict[int, str]:
    with connect() as c:
        return dict(c.execute("SELECT book_id, phase FROM book_mind WHERE book_id >= 990000"))


def test_mind_pending_skips_projected_books(repos, books_rows):
    _book(990001, "completed")
    _book(990002, "completed")
    repos.record_book(990001, "demand", None, None, TODAY, "pending")
    repos.record_book(990002, "demand", None, None, TODAY, "projected")
    pending = [p for p in repos.mind_pending() if p[0] >= 990000]
    assert pending == [(990001, "pending")]
    repos.set_mind_phase(990001, "projected")
    assert [p for p in repos.mind_pending() if p[0] >= 990000] == []


def test_mind_pending_is_every_completed_book_growth_first(repos, books_rows):
    """Any book with a mind row, not only growth's; an ingestion that did not
    complete is left out. No fragment here: the tie falls to the id."""
    for book_id in (990041, 990042, 990043, 990044):
        _book(book_id, "completed" if book_id != 990044 else "vectors")
        repos.mind_ingested(book_id, annotated=False)
    repos.record_book(990043, "demand", None, None, TODAY, "pending")
    assert [p for p in repos.mind_pending() if p[0] >= 990000] == [
        (990043, "pending"), (990041, "pending"), (990042, "pending")]


def _fragments(book_id: int, specs: list[tuple]) -> None:
    """One division and a fragment per spec `(path, words, indexable, role,
    annotation)`, `annotation` None or `(prompt_version, status)`."""
    with connect() as c:
        c.execute("INSERT INTO division (book_id, path, \"order\", depth, role, voice)"
                  " VALUES (%s, '1', 1, 0, 'content', 'author')", (book_id,))
        for order, (path, words, indexable, role, annotation) in enumerate(specs):
            c.execute(
                "INSERT INTO fragment (book_id, path, division_path, work_key, global_order,"
                " breadcrumb, text, type, role, voice, language, fts_config, word_count,"
                " indexable, tsv) VALUES (%s, %s, '1', 'test', %s, '', 'x', 'paragraph', %s,"
                " 'author', 'en', 'english', %s, %s, to_tsvector('simple', 'x'))",
                (book_id, path, order, role, words, indexable))
            if annotation is not None:
                c.execute("INSERT INTO fragment_annotation (book_id, path, text_sha,"
                          " prompt_version, model, status) VALUES (%s, %s, 's', %s, 'm', %s)",
                          (book_id, path, *annotation))


def test_mind_pending_orders_by_the_fragments_left_to_annotate(repos, books_rows):
    """Not by the eligible count: a big book nearly done goes before a small
    untouched one. Another prompt's `ok` and an `error` are still left; an
    ineligible fragment never counts."""
    from infrastructure.annotation.llm_annotator import PROMPT_VERSION

    for book_id in (990071, 990072, 990073):
        _book(book_id, "completed")
        repos.mind_ingested(book_id, annotated=False)
    ok = (PROMPT_VERSION, "ok")
    # 10 eligible, 9 done: 1 left.
    _fragments(990071, [(f"p{i}", 100, True, "content", ok if i else None)
                        for i in range(10)])
    # 3 eligible, none done: 3 left.
    _fragments(990072, [(f"p{i}", 100, True, "content", None) for i in range(3)])
    # 2 left (an old prompt's ok, a current error), and ineligible ones.
    _fragments(990073, [("p0", 100, True, "content", ("a0", "ok")),
                        ("p1", 100, True, "content", (PROMPT_VERSION, "error")),
                        ("p2", 5, True, "content", None),
                        ("p3", 100, False, "content", None),
                        ("p4", 100, True, "title_page", None),
                        ("p5", 5, True, "content", None)])
    assert [p[0] for p in repos.mind_pending() if p[0] >= 990000] == [
        990071, 990073, 990072]
    # A growth book still goes first, whatever it has left.
    repos.record_book(990072, "demand", None, None, TODAY, "pending")
    assert [p[0] for p in repos.mind_pending() if p[0] >= 990000] == [
        990072, 990071, 990073]


def test_the_ingest_resets_the_mind_and_a_record_never_moves_it_back(repos, books_rows):
    _book(990051, "completed")
    repos.mind_ingested(990051, annotated=True)
    assert _minds() == {990051: "annotated"}
    repos.set_mind_phase(990051, "projected")
    # A followup run again: the row is no longer pending, so it stays.
    repos.record_book(990051, "user", None, None, TODAY, "pending")
    assert _minds() == {990051: "projected"}
    # A reingest rewrote the text: the mind starts over.
    repos.mind_ingested(990051, annotated=False)
    assert _minds() == {990051: "pending"}
    repos.record_book(990051, "user", None, None, TODAY, "annotated")
    assert _minds() == {990051: "annotated"}


def test_seed_minds_gives_every_completed_book_a_row_once(repos, books_rows):
    _book(990061, "completed")
    _book(990062, "completed")
    _book(990063, "vectors")
    with connect() as c:
        # A growth book from before `book_mind`: its phase lived in growth_book.
        c.execute("INSERT INTO growth_book (book_id, origin, completed_day, mind_phase)"
                  " VALUES (990062, 'demand', %s, 'related')", (TODAY,))
    assert repos.seed_minds() >= 2
    assert _minds() == {990061: "pending", 990062: "related"}
    assert repos.seed_minds() == 0


def test_unchecked_lists_completed_attempts_not_yet_checked(repos):
    gap = _gap()
    a = _attempt(repos, gap, 990001)
    assert a not in [x.id for x in repos.unchecked()]  # still pending
    repos.finish_attempt(a, "completed")
    assert a in [x.id for x in repos.unchecked()]
    repos.check_attempt(a, "deferred", 0, 3)
    assert a in [x.id for x in repos.unchecked()]
    repos.check_attempt(a, "open", 1, 3)
    assert a not in [x.id for x in repos.unchecked()]


def test_a_deferred_check_is_counted_and_deferred_out_leaves_unchecked(repos):
    gap = _gap()
    a = _attempt(repos, gap, 990001)
    repos.finish_attempt(a, "completed")
    repos.check_attempt(a, "deferred", 0, 3)
    repos.check_attempt(a, "deferred", 0, 3)
    # Budget or quota: still unchecked, never counted toward deferred_out.
    repos.check_attempt(a, "deferred", 0, 3, count_deferral=False)
    [got] = [x for x in repos.unchecked() if x.id == a]
    assert got.deferrals == 2
    repos.check_attempt(a, "deferred_out", 0, 3)
    assert a not in [x.id for x in repos.unchecked()]
    assert repos.attempt(a).deferrals == 2


def test_unchecked_skips_closed_gaps(repos):
    gap = _gap("closed")
    a = _attempt(repos, gap, 990001)
    repos.finish_attempt(a, "completed")
    assert a not in [x.id for x in repos.unchecked()]


def test_the_ledger_counts_cycles_and_calls_per_role(ledger):
    n = ledger.next_cycle()
    assert ledger.next_cycle() == n + 1
    ledger.add_llm_call("test-c", "judge")
    ledger.add_llm_call("test-c", "judge")
    ledger.add_llm_call("test-c", "librarian")
    assert ledger.llm_used("test-c") == 3
    assert ledger.llm_used("test-none") == 0


def test_llm_calls_by_role(ledger):
    ledger.add_llm_call("test-c2", "judge")
    ledger.add_llm_call("test-c2", "judge")
    ledger.add_llm_call("test-c2", "writer")
    assert ledger.llm_calls("test-c2") == {"judge": 2, "writer": 1}
    assert ledger.llm_calls("test-none") == {}


def test_an_inherited_book_has_no_completed_day_and_never_counts(repos):
    before = repos.counted_on(TODAY)
    repos.record_book(990010, "demand", None, None, None, "pending", inherited_from="0.0.97")
    assert repos.counted_on(TODAY) == before
    # Recorded before its ingest: no `book` row yet, so no mind row either
    # (the ingest writes it), and the inherited list reads it as pending.
    assert _minds() == {}
    assert repos.inherited("0.0.97")[0]["mind_phase"] == "pending"
    with connect() as c:
        assert c.execute("SELECT inherited_from, completed_day FROM growth_book"
                         " WHERE book_id = 990010").fetchone() == ("0.0.97", None)


def test_the_books_of_a_cycle_carry_their_mind_phase(repos, books_rows):
    _book(990011, "completed")
    gap = _gap()
    first = repos.start_attempt(Attempt(gap, 990011, "demand", cycle_id="test-c1"))
    second = repos.start_attempt(Attempt(gap, 990012, "citation", cycle_id="test-c1"))
    repos.start_attempt(Attempt(gap, 990013, "demand", cycle_id="test-other"))
    repos.record_book(990011, "demand", gap, first, TODAY, "annotated")
    got = repos.of_cycle("test-c1")
    assert got == [
        {"book_id": 990011, "origin": "demand", "gap_id": gap, "attempt_id": first,
         "attempt_state": "pending", "mind_phase": "annotated"},
        {"book_id": 990012, "origin": "citation", "gap_id": gap, "attempt_id": second,
         "attempt_state": "pending", "mind_phase": None}]
    assert repos.of_cycle("test-none") == []


def test_the_inherited_books_are_read_by_their_source_version(repos):
    repos.record_book(990020, "demand", None, None, None, "pending", inherited_from="0.0.95")
    repos.record_book(990021, "demand", None, None, None, "pending", inherited_from="0.0.96")
    repos.record_book(990022, "citation", None, None, None, "pending", inherited_from="0.0.95")
    assert repos.inherited("0.0.95") == [
        {"book_id": 990020, "origin": "demand", "gap_id": None, "attempt_id": None,
         "attempt_state": None, "mind_phase": "pending"},
        {"book_id": 990022, "origin": "citation", "gap_id": None, "attempt_id": None,
         "attempt_state": None, "mind_phase": "pending"}]
    assert repos.inherited("0.0.94") == []
    # A cycle's books are its attempts' only: a version is never a cycle id.
    assert repos.of_cycle("0.0.95") == []


def test_coverage_refusals_are_the_failed_attempts_refused_by_coverage(repos):
    gap = _gap()
    refused = _attempt(repos, gap, 990014)
    repos.finish_attempt(refused, "failed", "coverage 61.5% below 90%. Pass allow_low_coverage")
    other = _attempt(repos, gap, 990015)
    repos.finish_attempt(other, "failed", "book 7 has no indexable fragments")
    still = _attempt(repos, gap, 990016)
    repos.finish_attempt(still, "completed", "coverage 61.5% below 90%")
    got = [a for a in repos.coverage_refusals() if a.book_id >= 990000]
    assert [(a.id, a.book_id, a.state) for a in got] == [(refused, 990014, "failed")]
    assert got[0].error.startswith("coverage 61.5%")


def test_last_invented_round_trips(ledger):
    before = ledger.last_invented()
    try:
        ledger.set_last_invented(before + 7)
        assert ledger.last_invented() == before + 7
    finally:
        ledger.set_last_invented(before)


def test_author_skips_round_trip(citations):
    citations.skip_author("test nobody", "Test Nobody", "no gutendex book")
    citations.skip_author("test nobody", "Test Nobody", "again")
    assert "test nobody" in citations.skipped_authors()
    with connect() as c:
        assert c.execute("SELECT count(*) FROM growth_author_skip WHERE key = 'test nobody'"
                         ).fetchone()[0] == 1


def test_citation_reads_return_plain_collections(citations):
    assert isinstance(citations.quoted_counts(), dict)
    assert isinstance(citations.catalogue_authors(), set)
    assert citations.quotes_of("Zzyzx Nobodyname", 5) == []
