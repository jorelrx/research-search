"""SearchLogRepository against the throwaway instance (ACERVO_VERSION=0.0.98)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from domain.growth.records import Feedback, Hit, Judgement, SearchRecord
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.search_log_repository import (
    SearchLogRepository,
)

pytestmark = pytest.mark.live

P = "test-growth "


@pytest.fixture
def repo(isolated_instance):
    with connect() as c:
        c.execute("DELETE FROM search_log WHERE question LIKE 'test-growth %'")
    yield SearchLogRepository()
    with connect() as c:
        c.execute("DELETE FROM search_log WHERE question LIKE 'test-growth %'")


def _rec(q, origin="api", status=200):
    return SearchRecord(P + q, {"top": 8}, [Hit(1, 1, "1.p1", 0.5, "T")], 10, status, origin)


def _age(search_id, days):
    with connect() as c:
        c.execute("UPDATE search_log SET ts = now() - make_interval(days => %s) WHERE id = %s",
                  (days, search_id))


def _judge(repo, sid, verdict, pv="j1"):
    repo.add_judgement(Judgement(sid, verdict, {"1:1.p1": "irrelevant"}, pv, "p", "m"))


def _since():
    return datetime.now(timezone.utc) - timedelta(days=1)


def _ours(records):
    """Only this module's rows: other live tests and real cycles leave
    their own `api`/`backlog` rows in the same instance, so callers also
    ask `to_judge` for far more rows than this module writes."""
    return [r for r in records if r.question.startswith(P)]


def test_a_record_round_trips_with_its_hits(repo):
    sid = repo.record(SearchRecord(P + "O que é ética?", {"top": 8},
                                   [Hit(1, 2680, "2.1.p3", 0.03, "Meditations")], 120, 200))
    got = repo.get(sid)
    assert got.hits[0].path == "2.1.p3"
    assert got.question_norm == P + "o que é ética"
    assert got.params == {"top": 8}
    assert repo.get(-1) is None


def test_to_judge_takes_one_search_per_question(repo):
    for _ in range(3):
        repo.record(_rec("Por que procrastino?"))
    repo.record(_rec("outra"))
    got = _ours(repo.to_judge(10_000, "j1", _since()))
    assert len(got) == 2


def test_to_judge_puts_the_backlog_first_and_skips_judged_and_answered(repo):
    api = repo.record(_rec("api"))
    old = repo.record(_rec("backlog", origin="backlog"))
    _age(old, 30)
    fb = repo.record(_rec("with feedback"))
    repo.add_feedback(Feedback(fb, "useful"))
    j1 = repo.record(_rec("judged j1"))
    _judge(repo, j1, "served")
    j0 = repo.record(_rec("judged j0"))
    _judge(repo, j0, "served", pv="j0")
    twin = repo.record(_rec("judged j1"))  # same question, judged through another search
    got = [r.id for r in _ours(repo.to_judge(10_000, "j1", _since()))]
    assert got[0] == old
    assert set(got) == {old, api, j0}
    assert fb not in got and j1 not in got and twin not in got


def test_a_search_is_judged_once_per_prompt_version(repo):
    sid = repo.record(_rec("once"))
    _judge(repo, sid, "served")
    _judge(repo, sid, "unserved")
    with connect() as c:
        n = c.execute("SELECT count(*) FROM search_judgement WHERE search_id = %s",
                      (sid,)).fetchone()[0]
    assert n == 1


def test_bad_unassigned_lets_the_client_win(repo):
    a = repo.record(_rec("a"))
    _judge(repo, a, "unserved")
    repo.add_feedback(Feedback(a, "useful"))
    b = repo.record(_rec("b"))
    _judge(repo, b, "served")
    repo.add_feedback(Feedback(b, "useless", passages=((1, "1.p1"),)))
    c_ = repo.record(_rec("c"))
    _judge(repo, c_, "unserved")
    got = [r.id for r in repo.bad_unassigned()]
    assert a not in got
    assert got == [b, c_]
    assert repo.has_question(P + "a", "api") and not repo.has_question(P + "a", "backlog")


def test_feedback_on_a_503_search_is_kept_but_never_makes_a_gap(repo):
    down = repo.record(_rec("outage", status=503))
    repo.add_feedback(Feedback(down, "useless"))
    with connect() as c:
        n = c.execute("SELECT count(*) FROM search_feedback WHERE search_id = %s",
                      (down,)).fetchone()[0]
    assert n == 1
    assert down not in [r.id for r in repo.bad_unassigned()]


def test_a_backlog_question_searched_during_an_outage_is_not_known(repo):
    repo.record(_rec("imported while down", origin="backlog", status=503))
    assert not repo.has_question(P + "imported while down", "backlog")
    repo.record(_rec("imported while down", origin="backlog"))
    assert repo.has_question(P + "imported while down", "backlog")


def test_one_path_in_two_books_is_two_rows(repo):
    sid = repo.record(SearchRecord(P + "twins", {}, [Hit(1, 11, "2.1.p3", 0.5, "A"),
                                                    Hit(2, 2680, "2.1.p3", 0.4, "B")], 10, 200))
    repo.add_judgement(Judgement(sid, "served", {"11:2.1.p3": "relevant",
                                                 "2680:2.1.p3": "irrelevant"}, "j1", "p", "m"))
    repo.add_feedback(Feedback(sid, "partial", passages=((11, "2.1.p3"), (2680, "2.1.p3"),
                                                         (11, "2.1.p3"))))
    with connect() as c:
        judged = c.execute(
            "SELECT p.book_id, p.path, p.verdict FROM search_judgement_passage p "
            "JOIN search_judgement j ON j.id = p.judgement_id WHERE j.search_id = %s "
            "ORDER BY p.book_id", (sid,)).fetchall()
        pointed = c.execute(
            "SELECT p.book_id, p.path FROM search_feedback_passage p "
            "JOIN search_feedback f ON f.id = p.feedback_id WHERE f.search_id = %s "
            "ORDER BY p.book_id", (sid,)).fetchall()
    assert judged == [(11, "2.1.p3", "relevant"), (2680, "2.1.p3", "irrelevant")]
    assert pointed == [(11, "2.1.p3"), (2680, "2.1.p3")]


def test_has_backlog_says_whether_any_backlog_search_exists(repo):
    with connect() as c:
        others = c.execute(
            "SELECT count(*) FROM search_log WHERE origin = 'backlog'").fetchone()[0]
    assert repo.has_backlog() is (others > 0)
    repo.record(_rec("first import", origin="backlog"))
    assert repo.has_backlog() is True


def test_bad_unassigned_ignores_rerun_request_and_invented_searches(repo):
    for origin in ("rerun", "request", "invented", "api"):
        _judge(repo, repo.record(_rec("origin " + origin, origin=origin)), "unserved")
    questions = [r.question for r in repo.bad_unassigned() if r.question.startswith(P + "origin ")]
    assert questions == [P + "origin api"]


def test_a_search_keeps_its_config_version(repo):
    sid = repo.record(SearchRecord(P + "cv", {}, [], 1, 200, config_version=7))
    assert repo.get(sid).config_version == 7
    assert repo.get(repo.record(SearchRecord(P + "cv0", {}, [], 1, 200))).config_version is None


def test_passage_verdicts_join_every_search_of_the_question(repo):
    s1 = repo.record(_rec("v"))
    s2 = repo.record(_rec("v?"))
    other = repo.record(_rec("w"))
    repo.add_judgement(Judgement(s1, "served", {"1:a": "relevant", "1:b": "irrelevant"},
                                 "j1", "p", "m"))
    repo.add_judgement(Judgement(s2, "partial", {"1:b": "partial"}, "j1", "p", "m"))
    repo.add_feedback(Feedback(s2, "useful", passages=((2, "c"),)))
    repo.add_feedback(Feedback(s2, "useless", passages=((9, "z"),)))
    repo.add_judgement(Judgement(other, "served", {"1:a": "relevant"}, "j1", "p", "m"))
    norm = repo.get(s1).question_norm
    got = repo.passage_verdicts([norm, "test-growth nothing"])
    assert got == {norm: {(1, "a"): "relevant", (1, "b"): "partial", (2, "c"): "client"}}


def test_a_client_mark_beats_a_judge_verdict(repo):
    sid = repo.record(_rec("cm"))
    repo.add_judgement(Judgement(sid, "unserved", {"1:a": "irrelevant"}, "j1", "p", "m"))
    repo.add_feedback(Feedback(sid, "partial", passages=((1, "a"),)))
    norm = repo.get(sid).question_norm
    assert repo.passage_verdicts([norm])[norm] == {(1, "a"): "client"}


def test_served_questions_are_traffic_only_and_the_client_wins(repo):
    ids = {}
    for name, origin in (("judged", "api"), ("complained", "api"), ("rerun", "rerun"),
                         ("praised", "api"), ("bad", "api")):
        ids[name] = repo.record(_rec(name, origin))
    for name in ("judged", "complained", "rerun"):
        repo.add_judgement(Judgement(ids[name], "served", {}, "j1", "p", "m"))
    repo.add_judgement(Judgement(ids["bad"], "unserved", {}, "j1", "p", "m"))
    repo.add_feedback(Feedback(ids["complained"], "useless"))
    repo.add_feedback(Feedback(ids["praised"], "useful"))
    _age(ids["judged"], 2)
    _age(ids["praised"], 1)
    got = [q for q, _ in repo.served_questions(500) if q.startswith(P)]
    assert got == [P + "praised", P + "judged"]
    assert len(repo.served_questions(1)) == 1
