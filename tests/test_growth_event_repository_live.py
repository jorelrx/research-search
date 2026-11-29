"""GrowthEventRepository against the throwaway instance (ACERVO_VERSION=0.0.98)."""
from __future__ import annotations

import psycopg
import pytest

from domain.growth.diary import GrowthEvent
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.growth_event_repository import (
    GrowthEventRepository,
)

pytestmark = pytest.mark.live


def _clean():
    with connect() as c:
        c.execute("DELETE FROM growth_event WHERE cycle_job_id LIKE 'test-%'")


@pytest.fixture
def repo(isolated_instance):
    _clean()
    yield GrowthEventRepository()
    _clean()


def test_events_round_trip_in_order(repo):
    assert repo.add("test-j1", [GrowthEvent("gap_opened", gap_id=4),
                                GrowthEvent("book_chosen", 4, 11, {"reason": "r"})]) == 2
    rows = repo.for_cycle("test-j1")
    assert [(r["kind"], r["gap_id"], r["book_id"]) for r in rows] == [
        ("gap_opened", 4, None), ("book_chosen", 4, 11)]
    assert rows[1]["data"] == {"reason": "r"}
    assert rows[0]["id"] < rows[1]["id"] and rows[0]["ts"]
    assert repo.counts(["test-j1", "test-none"]) == {"test-j1": 2}


def test_no_events_write_nothing(repo):
    assert repo.add("test-j3", []) == 0
    assert repo.for_cycle("test-j3") == [] and repo.counts([]) == {}


def test_events_of_a_gap_span_cycles_and_the_empty_key(repo):
    repo.add("test-g1", [GrowthEvent("gap_opened", gap_id=987654),
                         GrowthEvent("gap_opened", gap_id=1)])
    repo.add("", [GrowthEvent("gap_reopened", gap_id=987654, data={"by": "api"})])
    try:
        got = repo.for_gap(987654)
        assert [(r["kind"], r["data"]) for r in got] == [("gap_opened", {}),
                                                         ("gap_reopened", {"by": "api"})]
        assert len(repo.for_gap(987654, limit=1)) == 1 and repo.for_gap(987655) == []
    finally:
        with connect() as c:
            c.execute("DELETE FROM growth_event WHERE cycle_job_id = '' AND gap_id = 987654")


def test_the_events_of_a_gap_past_the_limit_are_the_newest_in_order(repo):
    repo.add("test-g2", [GrowthEvent("gap_opened", gap_id=987656, data={"n": n})
                         for n in range(5)])
    got = repo.for_gap(987656, limit=3)
    assert [r["data"]["n"] for r in got] == [2, 3, 4]
    assert [r["id"] for r in got] == sorted(r["id"] for r in got)


def test_an_unknown_kind_is_refused_by_the_vocabulary(repo):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        repo.add("test-j2", [GrowthEvent("gap_exploded")])
