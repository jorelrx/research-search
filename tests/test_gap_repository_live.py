"""GapRepository against the throwaway instance (ACERVO_VERSION=0.0.98)."""
from __future__ import annotations

import pytest

from domain.growth.records import Feedback, Hit, Judgement, SearchRecord
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.gap_repository import GapRepository
from infrastructure.persistence.postgres.repositories.search_log_repository import (
    SearchLogRepository,
)

pytestmark = pytest.mark.live

P = "test-growth "


def _clean():
    with connect() as c:
        c.execute("DELETE FROM gap WHERE id IN (SELECT g.gap_id FROM gap_question g "
                  "JOIN search_log l ON l.id = g.search_id WHERE l.question LIKE 'test-growth %')")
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
