"""`SearchLogRepository.record` over a scripted connection: one statement for
all the hits, and a statement timeout inside the transaction."""
from __future__ import annotations

from contextlib import contextmanager

from domain.growth.records import Hit, SearchRecord
from infrastructure.persistence.postgres.repositories import search_log_repository as module


class FakeCursor:
    def __init__(self, connection):
        self.connection = connection

    def executemany(self, sql, rows):
        self.connection.calls.append(("executemany", sql, list(rows)))


class FakeConnection:
    def __init__(self):
        self.calls: list[tuple] = []

    def execute(self, sql, params=None):
        self.calls.append(("execute", sql, params))
        return self

    def fetchone(self):
        return (17,)

    @contextmanager
    def cursor(self):
        yield FakeCursor(self)


def _install(monkeypatch):
    connection = FakeConnection()
    timeouts = []

    @contextmanager
    def connect(*, timeout=None):
        timeouts.append(timeout)
        yield connection
    monkeypatch.setattr(module, "connect", connect)
    return connection, timeouts


def test_record_writes_every_hit_in_one_statement(monkeypatch) -> None:
    connection, timeouts = _install(monkeypatch)
    hits = [Hit(i, 2680, f"2.1.p{i}", 0.5, "T") for i in range(1, 9)]
    assert module.SearchLogRepository().record(
        SearchRecord("q", {}, hits, 10, 200)) == 17
    assert timeouts == [module.RECORD_TIMEOUT]
    kinds = [c[0] for c in connection.calls]
    assert kinds.count("executemany") == 1
    assert sum("search_hit" in c[1] for c in connection.calls) == 1
    (_, _, rows), = [c for c in connection.calls if c[0] == "executemany"]
    assert rows == [(17, h.rank, h.book_id, h.path, h.score, h.book_title) for h in hits]


def test_record_bounds_every_statement_inside_its_transaction(monkeypatch) -> None:
    connection, _ = _install(monkeypatch)
    module.SearchLogRepository().record(SearchRecord("q", {}, [], 10, 200))
    first = connection.calls[0]
    assert first[0] == "execute" and first[1] == "SET LOCAL statement_timeout = '1s'"
    assert not any(c[0] == "executemany" for c in connection.calls)
