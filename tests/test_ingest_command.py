"""`acervo ingest`'s CLI wrapper: the balance line must not contradict the
skip note.

`IngestBook.__call__` returns `"skipped": True` for a book already complete
under matching versions. Before this test existed, the command counted that
same call as `ok += 1`, so a run that printed `book 1656 already ingested ·
skipped` also printed `balance: 1 ingested · 0 failed` in the same breath —
the two lines contradicted each other and undid the signal the whole
resume/skip feature exists to send.
"""
from __future__ import annotations

import argparse

import presentation.cli.commands.ingest as ingest_command


class _FakeContainer:
    """Stands in for `presentation.cli.container.Container`: only
    `ingest_book` is exercised by `ingest_command.run`."""

    def __init__(self, results: dict) -> None:
        self._results = results

    def ingest_book(self, book_id: int, reingest: bool = False) -> dict:
        result = self._results[book_id]
        if isinstance(result, Exception):
            raise result
        return result


def _skipped(book_id: int) -> dict:
    return {"book_id": book_id, "title": "", "fragments": 0, "vectors": 0,
            "skipped": True}


def _ingested(book_id: int, title: str = "Apology") -> dict:
    return {"book_id": book_id, "title": title, "fragments": 3, "vectors": 12,
            "skipped": False}


def _run(monkeypatch, capsys, results: dict, ids: list[int], reingest: bool = False):
    monkeypatch.setattr(ingest_command, "build",
                         lambda progress=None: _FakeContainer(results))
    args = argparse.Namespace(ids=ids, reingest=reingest)
    exit_code = ingest_command.run(args)
    return exit_code, capsys.readouterr().out


def test_a_skipped_book_is_not_counted_as_ingested(monkeypatch, capsys):
    exit_code, out = _run(monkeypatch, capsys, {1656: _skipped(1656)}, [1656])
    assert exit_code == 0
    assert "balance: 0 ingested · 1 skipped · 0 failed" in out


def test_a_fresh_ingest_is_counted_as_ingested_not_skipped(monkeypatch, capsys):
    exit_code, out = _run(monkeypatch, capsys, {1656: _ingested(1656)}, [1656])
    assert exit_code == 0
    assert "balance: 1 ingested · 0 skipped · 0 failed" in out


def test_ingested_skipped_and_failed_are_each_counted_separately(monkeypatch, capsys):
    results = {
        1656: _skipped(1656),
        11: _ingested(11, "Alice's Adventures in Wonderland"),
        22622: RuntimeError("boom"),
    }
    exit_code, out = _run(monkeypatch, capsys, results, [1656, 11, 22622])
    assert exit_code == 1
    assert "balance: 1 ingested · 1 skipped · 1 failed (22622)" in out
