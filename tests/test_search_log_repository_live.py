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
    repo.add_judgement(Judgement(sid, verdict, {"1.p1": "irrelevant"}, pv, "p", "m"))


def _since():
    return datetime.now(timezone.utc) - timedelta(days=1)


def test_a_record_round_trips_with_its_hits(repo):
    sid = repo.record(SearchRecord(P + "O que é ética?", {"top": 8},
                                   [Hit(1, 2680, "2.1.p3", 0.03, "Meditations")], 120, 200))
    got = repo.get(sid)
    assert got.hits[0].path == "2.1.p3"
    assert got.question_norm == P + "o que é ética?"
    assert got.params == {"top": 8}
    assert repo.get(-1) is None


def test_to_judge_takes_one_search_per_question(repo):
    for _ in range(3):
        repo.record(_rec("Por que procrastino?"))
    repo.record(_rec("outra"))
    got = repo.to_judge(10, "j1", _since())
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
    got = [r.id for r in repo.to_judge(10, "j1", _since())]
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
    repo.add_feedback(Feedback(b, "useless", paths=("1.p1",)))
    c_ = repo.record(_rec("c"))
    _judge(repo, c_, "unserved")
    got = [r.id for r in repo.bad_unassigned()]
    assert a not in got
    assert got == [b, c_]
    assert repo.has_question(P + "a", "api") and not repo.has_question(P + "a", "backlog")
