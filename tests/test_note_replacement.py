"""Replacing a book with no notes removes the previous edition's notes."""
from contextlib import contextmanager
from types import SimpleNamespace

from infrastructure.persistence.postgres.repositories import note_repository


def test_an_empty_note_list_clears_previous_notes(monkeypatch):
    executed = []

    @contextmanager
    def cursor():
        yield SimpleNamespace(execute=lambda sql, params: executed.append((sql, params)))

    @contextmanager
    def connect():
        yield SimpleNamespace(cursor=cursor)

    monkeypatch.setattr(note_repository, "connect", connect)
    note_repository.NoteRepository().save_many(11, [])
    assert executed == [("DELETE FROM note WHERE book_id = %s", (11,))]
