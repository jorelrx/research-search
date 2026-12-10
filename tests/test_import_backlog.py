"""ImportBacklog: new questions searched once, recorded as backlog, idempotent."""
from __future__ import annotations

import pytest

from application.growth.import_backlog import ImportBacklog
from application.growth.record_search import RecordSearch
from shared.exceptions import JobCancelled


class FakeLog:
    def __init__(self, known: bool = False, backlog: bool = False):
        self.known = known
        self.backlog = backlog
        self.records = []
        self.asked = []

    def has_backlog(self):
        return self.backlog

    def has_question(self, norm, origin):
        self.asked.append((norm, origin))
        return self.known

    def record(self, r):
        self.records.append(r)
        return len(self.records)


class FakeSearch:
    def __init__(self, warnings=None, strategies=("dense", "lexical"), raises=None):
        self.strategies = list(strategies)
        self.warnings = warnings or []
        self.raises = raises or {}
        self.calls = []

    def __call__(self, question, filters, top=None):
        self.calls.append(question)
        if question in self.raises:
            raise self.raises[question]
        return [], 0, self.warnings


def _import(search, log, unanswered, bad):
    return ImportBacklog(search, RecordSearch(log), log)(unanswered, bad)


def test_each_new_question_is_searched_and_recorded_as_backlog() -> None:
    log, search = FakeLog(), FakeSearch()
    result = _import(search, log, ["What is free will?\n", "  "],
                     ['{"query": "what is  FREE will?"}', '{"query": "other"}', "junk"])
    assert result == {"imported": 2, "skipped": 0, "failed": 0}
    assert search.calls == ["What is free will?", "other"]
    assert [r.origin for r in log.records] == ["backlog", "backlog"]
    assert all(r.status == 200 and r.params == {"top": None} for r in log.records)
    assert ("what is free will", "backlog") in log.asked


def test_a_second_import_skips_everything() -> None:
    log, search = FakeLog(known=True), FakeSearch()
    result = _import(search, log, ["a", "b"], ['{"query": "c"}'])
    assert result == {"imported": 0, "skipped": 3, "failed": 0}
    assert search.calls == [] and log.records == []


def test_a_broken_acervo_records_503() -> None:
    log = FakeLog()
    search = FakeSearch(warnings=["dense: down", "lexical: down"])
    _import(search, log, ["q"], [])
    assert log.records[0].status == 503


def test_a_question_whose_search_raises_is_failed_and_the_import_goes_on() -> None:
    log = FakeLog()
    search = FakeSearch(raises={"b": RuntimeError("qdrant down")})
    result = _import(search, log, ["a", "b", "c"], [])
    assert result == {"imported": 2, "skipped": 0, "failed": 1}
    assert search.calls == ["a", "b", "c"]
    assert [r.question for r in log.records] == ["a", "c"]


def test_a_cancelled_job_still_stops_the_import() -> None:
    log = FakeLog()
    search = FakeSearch(raises={"a": JobCancelled("j")})
    with pytest.raises(JobCancelled):
        _import(search, log, ["a", "b"], [])
    assert search.calls == ["a"]


@pytest.mark.parametrize("backlog", [False, True])
def test_the_import_is_done_once_any_backlog_search_exists(backlog) -> None:
    log = FakeLog(backlog=backlog)
    assert ImportBacklog(FakeSearch(), RecordSearch(log), log).already_imported() is backlog


class Resolvable:
    """A configured search: `resolve()` hands out the search that answers."""

    strategies = ["dense", "lexical"]

    def __init__(self, resolved):
        self.resolved = resolved
        self.resolves = 0

    def resolve(self):
        self.resolves += 1
        return self.resolved

    def __call__(self, question, filters, top=None):
        raise AssertionError("the base search is never called directly")


def test_the_import_resolves_the_search_once_per_question() -> None:
    log = FakeLog()
    # The active configuration has one strategy and it warned: the 503 rule
    # counts the resolved strategies, not the base's two.
    resolved = FakeSearch(warnings=["dense: down"], strategies=("dense",))
    resolved.config_version = 6
    base = Resolvable(resolved)
    _import(base, log, ["a", "b"], [])

    assert base.resolves == 2 and resolved.calls == ["a", "b"]
    assert [(r.status, r.config_version) for r in log.records] == [(503, 6), (503, 6)]
