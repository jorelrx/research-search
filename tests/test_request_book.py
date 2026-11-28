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

    def __init__(self):
        self.calls = []

    def __call__(self, question, filters, top=None):
        self.calls.append((question, top))
        return [], 0, []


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


def _request(log: FakeLog):
    search, gaps = FakeSearch(), FakeGaps()
    return RequestBook(search, RecordSearch(log), gaps, FakeEncoder()), search, gaps


def test_a_request_becomes_a_user_gap_already_missing() -> None:
    log = FakeLog()
    request, search, gaps = _request(log)
    assert request("livros sobre marés") == 7
    assert search.calls == [("livros sobre marés", None)]
    assert [(r.origin, r.params) for r in log.records] == [("request", {"top": None})]
    assert gaps.created == [(41, "livros sobre marés", [0.5, 0.5], "user", "diagnosed",
                             "missing")]


def test_a_request_that_could_not_be_recorded_fails() -> None:
    request, _search, gaps = _request(FakeLog(fail=True))
    with pytest.raises(RuntimeError, match="request not recorded"):
        request("livros sobre marés")
    assert gaps.created == []
