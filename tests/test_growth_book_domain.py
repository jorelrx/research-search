from datetime import datetime

import pytest

from domain.growth.books import (DEFERRED_OUT, MAX_DEFERRALS, MAX_TRANSIENT_ERRORS,
                                 by_author, candidate_from_row, cited_authors,
                                 deferred_out, failed_for_good, rank_candidates)
from domain.growth.gaps import GapSummary, closure_outcome, gap_priority, wide_pool
from domain.growth.records import (BOOK_ORIGINS, GAP_ORIGINS, LLM_ROLES, SEARCH_ORIGINS,
                                   TRAFFIC_ORIGINS, book_origin_of)
from domain.growth.settings import GrowthSettings
from domain.jobs.job import JobKind


def ROW(book_id, *, html=True, downloads=0, author="Kant, Immanuel", title="T"):
    formats = {"text/html": "u"} if html else {"text/plain; charset=utf-8": "u"}
    return {"id": book_id, "title": title, "authors": [{"name": author}], "subjects": ["S"],
            "languages": ["en"], "summaries": ["x" * 900], "formats": formats,
            "download_count": downloads}


def test_the_vocabulary_of_phase_two():
    assert SEARCH_ORIGINS == ("api", "backlog", "invented", "request", "rerun")
    assert TRAFFIC_ORIGINS == ("api", "backlog")
    assert LLM_ROLES == ("judge", "librarian", "inventor")
    assert BOOK_ORIGINS == ("demand", "citation", "invented", "user")
    assert [book_origin_of(o) for o in GAP_ORIGINS] == ["demand", "invented", "user"]
    assert (JobKind.GROWTH_FOLLOWUP, JobKind.GROWTH_MIND) == ("growth_followup", "growth_mind")


def test_a_row_without_html_is_no_candidate():
    assert candidate_from_row(ROW(1, html=False)) is None
    c = candidate_from_row(ROW(7, downloads=10))
    assert (c.book_id, c.authors, c.download_count, len(c.summary)) == (7, ("Kant, Immanuel",), 10, 600)


def test_candidates_rank_by_terms_then_downloads_and_skip_the_excluded():
    found = {"kant": [ROW(1, downloads=5), ROW(2, downloads=900)],
             "critique": [ROW(1, downloads=5)], "x": [ROW(3, downloads=99999), ROW(4, html=False)]}
    assert [(c.book_id, c.terms) for c in rank_candidates(found, exclude={3})] == [(1, 2), (2, 1)]


def test_rank_candidates_keeps_the_limit():
    found = {"t": [ROW(i, downloads=i) for i in range(30)]}
    assert len(rank_candidates(found, exclude=set(), limit=10)) == 10


def test_by_author_keeps_the_rows_of_that_thinker():
    rows = [ROW(1, author="Hume, David"), ROW(2, author="Smith, Adam")]
    assert [r["id"] for r in by_author(rows, "David Hume")] == [1]


def test_cited_authors_unify_names_and_drop_the_catalogue_and_the_skipped():
    quoted = {"G. T. Fechner": 3, "Gustav Theodor Fechner": 5, "Immanuel Kant": 9,
              "Wundt": 2, "Wilhelm Wundt": 4, "Nobody Here": 7}
    assert cited_authors(quoted, {"Immanuel Kant"}, {"nobody here"}) == [
        ("Gustav Theodor Fechner", 8), ("Wilhelm Wundt", 6)]


def test_gap_priority_puts_user_first_then_size_then_feedback_then_age():
    t0, t1 = datetime(2026, 11, 1), datetime(2026, 11, 2)
    g = lambda i, origin="demand", n=1, fb=False, t=t0: GapSummary(i, origin, "diagnosed", "missing", "", n, fb, t, 0)
    ordered = sorted([g(1), g(2, n=3), g(3, fb=True), g(4, origin="user"), g(5, t=t1, fb=True)], key=gap_priority)
    assert [x.id for x in ordered] == [4, 2, 3, 5, 1]


@pytest.mark.parametrize("served,unserved,total,outcome", [
    (2, 0, 3, "closed"), (0, 2, 3, "open"), (1, 1, 3, None),
    (2, 2, 4, "open"), (3, 0, 4, "closed"), (0, 0, 0, "open")])
def test_a_gap_closes_on_a_majority_of_its_questions(served, unserved, total, outcome):
    assert closure_outcome(served, unserved, total) == outcome


def test_the_wide_pool_leaves_out_the_original_and_orders_fused_first():
    original = [(1, "a"), (1, "b")]
    fused = [(1, "a"), (2, "x"), (1, "c")]
    per_book = [[(1, "b"), (1, "d")], [(2, "x"), (2, "y")]]
    assert wide_pool(original, fused, per_book) == [(2, "x"), (1, "c"), (1, "d"), (2, "y")]
    assert len(wide_pool([], [(9, str(i)) for i in range(50)], [])) == 24


def test_phase_two_settings_defaults_and_validation():
    gs = GrowthSettings()
    assert (gs.daily_limit, gs.max_book_attempts, gs.invent_every,
            gs.invent_count, gs.diagnose_questions) == (1, 3, 3, 5, 3)
    bad = GrowthSettings(daily_limit=-1, max_book_attempts=0, invent_every=0, invent_count=21,
                         diagnose_questions=11, librarian_provider="gpt", inventor_provider="x")
    assert len(bad.validate(("codex", "lm-studio", "claude"))) == 7


@pytest.mark.parametrize("failed,errors,excluded", [
    (1, 0, True), (0, 2, False), (0, 3, True), (0, 0, False), (2, 5, True)])
def test_a_book_is_failed_for_good_by_its_fault_or_by_three_transient_errors(
        failed, errors, excluded):
    """One `failed` attempt is the book's fault; a transient `error` says
    nothing about the book, but three of them (any gap) stop offering it."""
    assert MAX_TRANSIENT_ERRORS == 3
    assert failed_for_good(failed, errors) is excluded


@pytest.mark.parametrize("deferrals,out", [(1, False), (2, False), (3, True), (4, True)])
def test_a_check_deferred_three_times_is_deferred_out(deferrals, out):
    assert MAX_DEFERRALS == 3 and DEFERRED_OUT == "deferred_out"
    assert deferred_out(deferrals) is out
