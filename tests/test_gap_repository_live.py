"""GapRepository against the throwaway instance (ACERVO_VERSION=0.0.98)."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from domain.growth.records import Feedback, Hit, Judgement, SearchRecord
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.gap_repository import GapRepository
from infrastructure.persistence.postgres.repositories.search_log_repository import (
    SearchLogRepository,
)

pytestmark = pytest.mark.live

P = "test-growth "
DAY = date(2026, 11, 28)


def _clean():
    with connect() as c:
        ids = ("(SELECT g.gap_id FROM gap_question g JOIN search_log l ON l.id = g.search_id "
               "WHERE l.question LIKE 'test-growth %')")
        c.execute(f"DELETE FROM growth_attempt WHERE gap_id IS NULL OR gap_id IN {ids}")
        c.execute(f"DELETE FROM gap WHERE id IN {ids}")
        c.execute("DELETE FROM search_log WHERE question LIKE 'test-growth %'")


@pytest.fixture
def repos(isolated_instance):
    _clean()
    yield SearchLogRepository(), GapRepository()
    _clean()


def test_gap_round_trip_lists_questions_with_their_verdicts(repos):
    log, gaps = repos
    s1 = log.record(SearchRecord(P + "one", {}, [Hit(1, 1, "1.p1", 0.5, "T")], 1, 200))
    s2 = log.record(SearchRecord(P + "two", {}, [], 1, 200))
    log.add_feedback(Feedback(s1, "useless"))
    log.add_judgement(Judgement(s2, "unserved", {}, "j1", "p", "m"))

    gap_id = gaps.create(s1, P + "one", [1.0, 0.0])
    assert gap_id in [g.id for g in gaps.open_centroids()]
    gaps.attach(gap_id, s2, [0.5, 0.5], 2)

    centroid = next(g for g in gaps.open_centroids() if g.id == gap_id)
    assert centroid.size == 2 and centroid.centroid == [0.5, 0.5]

    got = gaps.get(gap_id)
    assert got["size"] == 2 and got["state"] == "open" and got["label"] == P + "one"
    by_id = {q["search_id"]: q for q in got["questions"]}
    assert by_id[s1]["feedback"] == "useless" and by_id[s1]["judgement"] is None
    assert by_id[s2]["feedback"] is None and by_id[s2]["judgement"] == "unserved"
    assert by_id[s1]["origin"] == "api"

    assert gap_id in [g["id"] for g in gaps.list("open", 500)]
    assert gap_id not in [g["id"] for g in gaps.list("closed", 500)]
    assert gaps.get(-1) is None
    assert all(
        r.id not in (s1, s2) for r in log.bad_unassigned())


def _search(log, q, **kw):
    return log.record(SearchRecord(P + q, {}, [Hit(1, 1, "1.p1", 0.5, "T")], 1, 200, **kw))


def test_a_user_gap_is_created_diagnosed_and_heads_the_queue(repos):
    log, gaps = repos
    a1, a2 = _search(log, "a1"), _search(log, "a2")
    b = _search(log, "b")
    u = _search(log, "u")
    ga = gaps.create(a1, P + "a1", [1.0, 0.0])
    gaps.attach(ga, a2, [1.0, 0.0], 2)
    gb = gaps.create(b, P + "b", [0.0, 1.0])
    gu = gaps.create(u, P + "u", [0.5, 0.5], origin="user", state="diagnosed",
                     diagnosis="missing")
    gaps.set_diagnosis(ga, "missing", {})
    gaps.set_diagnosis(gb, "missing", {})
    queue = [g.id for g in gaps.queue()]
    mine = [i for i in queue if i in (ga, gb, gu)]
    assert mine == [gu, ga, gb]
    assert not {ga, gb, gu} & {g.id for g in gaps.to_diagnose()}
    summary = next(g for g in gaps.queue() if g.id == ga)
    assert summary.distinct_questions == 2 and summary.has_feedback is False
    assert gaps.get(gu)["origin"] == "user" and gaps.get(gu)["diagnosis"] == "missing"


def test_questions_are_one_per_question_with_the_latest_feedback(repos):
    log, gaps = repos
    s1 = _search(log, "one")
    s2 = _search(log, "one")
    s3 = _search(log, "two")
    log.add_feedback(Feedback(s1, "useless"))
    log.add_feedback(Feedback(s2, "useful"))
    gap_id = gaps.create(s1, P + "one", [1.0, 0.0])
    gaps.attach(gap_id, s2, [1.0, 0.0], 2)
    gaps.attach(gap_id, s3, [1.0, 0.0], 3)
    questions = gaps.questions(gap_id)
    assert len(questions) == 2
    assert questions[0].feedback == "useful" and questions[0].record.id == s2
    assert questions[0].record.hits and questions[1].feedback is None


def test_a_stuck_gap_reopens_when_a_bad_question_lands_on_it(repos):
    log, gaps = repos
    s1, s2 = _search(log, "x"), _search(log, "y")
    gap_id = gaps.create(s1, P + "x", [1.0, 0.0])
    gaps.add_book_attempt(gap_id)
    assert gaps.add_book_attempt(gap_id) == 2
    gaps.set_diagnosis(gap_id, "missing", {})
    gaps.set_state(gap_id, "stuck")
    gaps.attach(gap_id, s2, [1.0, 0.0], 2)
    got = gaps.get(gap_id)
    assert got["state"] == "open" and got["book_attempts"] == 0 and got["diagnosis"] is None
    # The old diagnosis' evidence does not survive the reopening.
    assert got["evidence"] == {}
    with connect() as c:
        assert c.execute("SELECT diagnosed_at FROM gap WHERE id = %s",
                         (gap_id,)).fetchone()[0] is None


def test_a_reopened_user_gap_is_diagnosed_anew(repos):
    log, gaps = repos
    user = gaps.create(_search(log, "ru"), P + "ru", [0.0, 1.0], origin="user",
                       state="diagnosed", diagnosis="missing")
    gaps.set_diagnosis(user, "missing", {"relevant": [], "questions": [1]})
    with connect() as c:
        c.execute("UPDATE gap SET diagnosed_at = now() - interval '9 days' WHERE id = %s",
                  (user,))
    gaps.set_state(user, "stuck")
    assert gaps.reopen(user) is True
    got = gaps.get(user)
    assert got["evidence"] == {}
    with connect() as c:
        age = c.execute("SELECT now() - diagnosed_at FROM gap WHERE id = %s",
                        (user,)).fetchone()[0]
    assert age.days == 0                              # the user said so again: now


def test_reopen_works_from_stuck_or_closed_only(repos):
    log, gaps = repos
    gap_id = gaps.create(_search(log, "r1"), P + "r1", [1.0, 0.0])
    assert gaps.reopen(gap_id) is False and gaps.reopen(-1) is False
    gaps.set_state(gap_id, "closed")
    assert gaps.get(gap_id)["state"] == "closed"
    assert gaps.reopen(gap_id) is True and gaps.get(gap_id)["state"] == "open"
    user = gaps.create(_search(log, "r2"), P + "r2", [0.0, 1.0], origin="user",
                       state="diagnosed", diagnosis="missing")
    gaps.set_state(user, "closed")
    assert gaps.reopen(user) is True
    got = gaps.get(user)
    assert got["state"] == "diagnosed" and got["diagnosis"] == "missing"


def test_get_lists_the_attempts(repos):
    log, gaps = repos
    gap_id = gaps.create(_search(log, "att"), P + "att", [1.0, 0.0])
    with connect() as c:
        c.execute("INSERT INTO growth_attempt (gap_id, origin) VALUES (%s, 'demand')", (gap_id,))
    attempts = gaps.get(gap_id)["attempts"]
    assert attempts[0]["state"] == "pending" and attempts[0]["origin"] == "demand"


def test_open_centroids_offers_a_stuck_gap(repos):
    log, gaps = repos
    gap_id = gaps.create(_search(log, "stk"), P + "stk", [1.0, 0.0])
    gaps.set_state(gap_id, "stuck")
    assert gap_id in [g.id for g in gaps.open_centroids()]
    assert {g.id: g.state for g in gaps.open_centroids()}[gap_id] == "stuck"


def test_a_gap_with_feedback_outranks_an_equally_wide_one_without(repos):
    log, gaps = repos
    plain = gaps.create(_search(log, "pl"), P + "pl", [1.0, 0.0])
    fb_search = _search(log, "fb")
    log.add_feedback(Feedback(fb_search, "useless"))
    with_fb = gaps.create(fb_search, P + "fb", [0.0, 1.0])
    gaps.set_diagnosis(plain, "missing", {})
    gaps.set_diagnosis(with_fb, "missing", {})
    queue = [g for g in gaps.queue() if g.id in (plain, with_fb)]
    assert [g.id for g in queue] == [with_fb, plain]
    assert queue[0].has_feedback is True and queue[1].has_feedback is False


def _gap(log, gaps, name, diagnosis=None):
    sid = log.record(SearchRecord(P + name, {}, [], 1, 200))
    gap_id = gaps.create(sid, P + name, [1.0, 0.0])
    if diagnosis:
        gaps.set_diagnosis(gap_id, diagnosis, {})
    return gap_id


def test_tune_targets_are_misranked_or_missing_after_a_book(repos):
    log, gaps = repos
    open_ = _gap(log, gaps, "open")
    zero = _gap(log, gaps, "zero", "missing")
    one = _gap(log, gaps, "one", "missing")
    gaps.add_book_attempt(one)
    mis = _gap(log, gaps, "mis", "misranked")
    closed = _gap(log, gaps, "closed", "misranked")
    gaps.set_state(closed, "closed")
    mine = {open_, zero, one, mis, closed}
    got = [g.id for g in gaps.tune_targets() if g.id in mine]
    assert set(got) == {one, mis}


def test_tune_attempts_count_and_reopen_resets_them(repos):
    log, gaps = repos
    g = _gap(log, gaps, "ta", "misranked")
    assert gaps.tune_attempts(g) == 0 and gaps.tune_attempts(-1) == 0
    gaps.add_tune_attempt([g], 2, DAY)
    gaps.add_tune_attempt([g], 3, DAY)
    gaps.add_tune_attempt([], 4, DAY)
    assert gaps.tune_attempts(g) == 2
    assert gaps.get(g)["tune_attempts"] == 2
    assert next(s for s in gaps.measured(("diagnosed",)) if s.id == g).tune_attempts == 2
    gaps.set_state(g, "stuck")
    assert gaps.reopen(g)
    assert gaps.tune_attempts(g) == 0
    # Reopened, the same (version, day) counts again.
    gaps.add_tune_attempt([g], 3, DAY)
    assert gaps.tune_attempts(g) == 1


def test_one_tune_attempt_per_gap_per_version_and_day(repos):
    log, gaps = repos
    g = _gap(log, gaps, "td", "misranked")
    gaps.add_tune_attempt([g], 2, DAY)
    gaps.add_tune_attempt([g], 2, DAY)                    # a manual tune, same day
    assert gaps.tune_attempts(g) == 1
    gaps.add_tune_attempt([g], 2, DAY + timedelta(days=1))
    gaps.add_tune_attempt([g], 3, DAY + timedelta(days=1))
    assert gaps.tune_attempts(g) == 3


def test_tuned_after_book_needs_a_tune_after_the_last_book_attempt(repos):
    log, gaps = repos
    g = _gap(log, gaps, "tb", "missing")

    def summary():
        return next(s for s in gaps.measured(("diagnosed",)) if s.id == g)

    assert summary().tuned_after_book is False
    gaps.add_book_attempt(g)
    gaps.add_tune_attempt([g], 2, DAY)
    assert summary().tuned_after_book is True
    gaps.add_book_attempt(g)                              # the tune now predates the book
    assert summary().tuned_after_book is False
    # The same (version, day) counts no attempt, but the tune ran on the new corpus.
    gaps.add_tune_attempt([g], 2, DAY)
    assert summary().tuned_after_book is True and summary().tune_attempts == 1
    gaps.set_state(g, "stuck")
    assert gaps.reopen(g)
    assert next(s for s in gaps.measured(("open",)) if s.id == g).tuned_after_book is False


def test_a_gap_outside_the_targets_keeps_zero_tune_attempts(repos):
    log, gaps = repos
    zero = _gap(log, gaps, "zero", "missing")
    one = _gap(log, gaps, "one", "missing")
    gaps.add_book_attempt(one)
    measured = {s.id for s in gaps.measured(("diagnosed",))}
    assert {zero, one} <= measured                    # both are covered by the measurement
    # a tune run bumps only the targets, never the measured set
    gaps.add_tune_attempt([t.id for t in gaps.tune_targets() if t.id in (zero, one)], 2, DAY)
    assert gaps.tune_attempts(zero) == 0 and gaps.tune_attempts(one) == 1


def test_evidence_is_merged_not_replaced(repos):
    log, gaps = repos
    g = _gap(log, gaps, "ev")
    assert gaps.evidence(-1) == {}
    gaps.set_diagnosis(g, "misranked", {"relevant": ["1:a"]})
    gaps.add_evidence(g, {"concept_route": True})
    assert gaps.evidence(g) == {"relevant": ["1:a"], "concept_route": True}


def test_the_config_a_gap_was_rechecked_under_is_kept_and_reset_on_reopen(repos):
    log, gaps = repos
    g = _gap(log, gaps, "rc", "misranked")
    summary = next(s for s in gaps.tune_targets() if s.id == g)
    assert summary.rechecked_config is None              # never rechecked
    gaps.set_rechecked(g, 7)
    gaps.set_rechecked(g, 9)                             # the last decision wins
    assert next(s for s in gaps.tune_targets() if s.id == g).rechecked_config == 9
    assert next(s for s in gaps.measured(("diagnosed",)) if s.id == g).rechecked_config == 9
    gaps.set_state(g, "stuck")
    assert gaps.reopen(g)
    assert next(s for s in gaps.measured(("open",)) if s.id == g).rechecked_config is None


def test_attach_says_whether_it_reopened_a_stuck_gap(repos):
    log, gaps = repos
    s1, s2, s3 = _search(log, "a"), _search(log, "b"), _search(log, "c")
    gap_id = gaps.create(s1, P + "a", [1.0, 0.0])
    assert gaps.attach(gap_id, s2, [1.0, 0.0], 2) is False
    gaps.set_state(gap_id, "stuck")
    assert gaps.attach(gap_id, s3, [1.0, 0.0], 3) is True
    assert gaps.get(gap_id)["state"] == "open"
    s4 = _search(log, "d")
    assert gaps.attach(gap_id, s4, [1.0, 0.0], 4) is False
