"""RequestBook: a user's request becomes a user gap already known to be missing."""
from __future__ import annotations

import pytest

from application.growth.record_search import RecordSearch
from application.growth.request_book import RequestBook


class FakeLog:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.records = []

    def record(self, r):
        if self.fail:
            raise RuntimeError("db down")
        self.records.append(r)
        return 41


class FakeSearch:
    strategies = ["dense", "lexical"]

    def __init__(self, broken=False):
        self.calls = []
        self.broken = broken

    def __call__(self, question, filters, top=None):
        self.calls.append((question, top))
        warnings = [f"{s}: down" for s in self.strategies] if self.broken else []
        return [], 0, warnings


class FakeGaps:
    def __init__(self):
        self.created = []

    def create(self, search_id, label, centroid, origin="demand", state="open",
               diagnosis=None):
        self.created.append((search_id, label, centroid, origin, state, diagnosis))
        return 7


class FakeEncoder:
    def dense(self, text):
        return [0.5, 0.5]


def _request(log: FakeLog, broken=False):
    search, gaps = FakeSearch(broken), FakeGaps()
    return RequestBook(search, RecordSearch(log), gaps, FakeEncoder()), search, gaps


def test_a_request_becomes_a_user_gap_already_missing() -> None:
    log = FakeLog()
    request, search, gaps = _request(log)
    assert request("livros sobre marés") == 7
    assert search.calls == [("livros sobre marés", None)]
    assert [(r.origin, r.params) for r in log.records] == [("request", {"top": None})]
    assert log.records[0].status == 200
    assert gaps.created == [(41, "livros sobre marés", [0.5, 0.5], "user", "diagnosed",
                             "missing")]


def test_a_broken_baseline_search_is_recorded_as_the_503_it_was() -> None:
    """The 503 rule: the baseline says the acervo was unwell, not that it was
    searched and lacked the book. The user's request still becomes a gap."""
    log = FakeLog()
    request, _search, gaps = _request(log, broken=True)
    assert request("livros sobre marés") == 7
    assert [r.status for r in log.records] == [503]
    assert len(gaps.created) == 1


def test_a_request_that_could_not_be_recorded_fails() -> None:
    request, _search, gaps = _request(FakeLog(fail=True))
    with pytest.raises(RuntimeError, match="request not recorded"):
        request("livros sobre marés")
    assert gaps.created == []


def test_a_request_resolves_the_search_once_and_records_its_config_version() -> None:
    class OneStrategy(FakeSearch):
        strategies = ["dense"]
        config_version = 3

    class Resolvable:
        strategies = ["dense", "lexical"]

        def __init__(self, resolved):
            self.resolved, self.resolves = resolved, 0

        def resolve(self):
            self.resolves += 1
            return self.resolved

    log = FakeLog()
    resolved = OneStrategy(broken=True)
    base = Resolvable(resolved)
    RequestBook(base, RecordSearch(log), FakeGaps(), FakeEncoder())("livros sobre marés")
    assert base.resolves == 1 and resolved.calls == [("livros sobre marés", None)]
    assert [(r.status, r.config_version) for r in log.records] == [(503, 3)]
