"""RecordSearch: hits in order, and a failing log never propagates."""
from __future__ import annotations

from application.growth.record_search import RecordSearch
from domain.chunking.fragment import Fragment
from domain.retrieval.passage import Passage


def _passage(path: str, score: float, title: str) -> Passage:
    fragment = Fragment(
        book_id=2680, path=path, division_path="2.1", work_key="w", global_order=1,
        breadcrumb="b", text="t", type="prose", role="content", voice="author",
        language="en", word_count=1)
    return Passage(fragment=fragment, score=score, strategies=["dense"],
                   scores_by_strategy={}, book_title=title, author_names=[], url="u")


class FakeLog:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.records = []

    def record(self, r):
        if self.fail:
            raise RuntimeError("db down")
        self.records.append(r)
        return 7


def test_record_search_ranks_hits_in_order() -> None:
    log = FakeLog()
    found = RecordSearch(log)("q", {"top": 2},
                              [_passage("1.p1", 0.5, "A"), _passage("1.p2", 0.4, "B")],
                              12, 200)
    assert found == 7
    record = log.records[0]
    assert [h.rank for h in record.hits] == [1, 2]
    assert [h.path for h in record.hits] == ["1.p1", "1.p2"]
    assert record.hits[0].book_title == "A" and record.hits[0].score == 0.5
    assert (record.took_ms, record.status, record.origin) == (12, 200, "api")


def test_record_search_swallows_a_failing_log() -> None:
    assert RecordSearch(FakeLog(fail=True))("q", {}, [], 1, 200) is None


def test_repository_record_asks_for_a_bounded_connection(monkeypatch) -> None:
    from contextlib import contextmanager
    from domain.growth.records import SearchRecord
    from infrastructure.persistence.postgres.repositories import search_log_repository as repo

    seen = {}

    @contextmanager
    def fake_connect(timeout=None):
        seen["timeout"] = timeout
        raise TimeoutError("pool exhausted")
        yield

    monkeypatch.setattr(repo, "connect", fake_connect)
    assert RecordSearch(repo.SearchLogRepository())("q", {}, [], 1, 200) is None
    assert seen["timeout"] == repo.RECORD_TIMEOUT <= 1.0


def test_the_config_version_reaches_the_record() -> None:
    log = FakeLog()
    RecordSearch(log)("q", {}, [], 3, 200, config_version=7)
    RecordSearch(log)("q", {}, [], 3, 200)
    assert [r.config_version for r in log.records] == [7, None]
