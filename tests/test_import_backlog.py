"""ImportBacklog: new questions searched once, recorded as backlog, idempotent."""
from __future__ import annotations

from application.growth.import_backlog import ImportBacklog
from application.growth.record_search import RecordSearch


class FakeLog:
    def __init__(self, known: bool = False):
        self.known = known
        self.records = []
        self.asked = []

    def has_question(self, norm, origin):
        self.asked.append((norm, origin))
        return self.known

    def record(self, r):
        self.records.append(r)
        return len(self.records)


class FakeSearch:
    def __init__(self, warnings=None, strategies=("dense", "lexical")):
        self.strategies = list(strategies)
        self.warnings = warnings or []
        self.calls = []

    def __call__(self, question, filters, top=None):
        self.calls.append(question)
        return [], 0, self.warnings


def _import(search, log, unanswered, bad):
    return ImportBacklog(search, RecordSearch(log), log)(unanswered, bad)


def test_each_new_question_is_searched_and_recorded_as_backlog() -> None:
    log, search = FakeLog(), FakeSearch()
    result = _import(search, log, ["What is free will?\n", "  "],
                     ['{"query": "what is  FREE will?"}', '{"query": "other"}', "junk"])
    assert result == {"imported": 2, "skipped": 0}
    assert search.calls == ["What is free will?", "other"]
    assert [r.origin for r in log.records] == ["backlog", "backlog"]
    assert all(r.status == 200 and r.params == {"top": None} for r in log.records)
    assert ("what is free will?", "backlog") in log.asked


def test_a_second_import_skips_everything() -> None:
    log, search = FakeLog(known=True), FakeSearch()
    result = _import(search, log, ["a", "b"], ['{"query": "c"}'])
    assert result == {"imported": 0, "skipped": 3}
    assert search.calls == [] and log.records == []


def test_a_broken_acervo_records_503() -> None:
    log = FakeLog()
    search = FakeSearch(warnings=["dense: down", "lexical: down"])
    _import(search, log, ["q"], [])
    assert log.records[0].status == 503
