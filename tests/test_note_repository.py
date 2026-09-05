"""Footnotes are parsed and were never stored.

`collect_footnotes` runs at gutenberg_parser.py:256 and the result sits on
`BookStructure.footnotes`, but nothing called `NoteRepository.save_many` — so
the `note` table was always empty, and the "cited notes" half of the
Neighborhood expansion never returned anything.
"""
from __future__ import annotations

import pytest

from domain.documents.note import Note


@pytest.mark.live
def test_notes_and_their_references_are_written(clean_book) -> None:
    from domain.chunking.fragment import Fragment
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.connection import connect
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )
    from infrastructure.persistence.postgres.repositories.note_repository import (
        NoteRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              divisions=[Division(path="1", role="content")])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])
    FragmentRepository().save_many([Fragment(
        book_id=999999, path="1.f1", division_path="1", work_key="probe|anon",
        global_order=0, text="Socrates spoke.", type="paragraph", role="content",
        voice="author", language="en", fts_config="english", word_count=2)])

    NoteRepository().save_many(999999, [
        Note(id="n1", label="[1]", text="See Book II.", references=["1.f1"])])

    with connect() as connection:
        notes = connection.execute(
            "SELECT note_id, label, text FROM note WHERE book_id = 999999").fetchall()
        references = connection.execute(
            "SELECT note_id, fragment_path FROM note_reference"
            " WHERE book_id = 999999").fetchall()

    assert notes == [("n1", "[1]", "See Book II.")]
    assert references == [("n1", "1.f1")]


@pytest.mark.live
def test_notes_round_trip(clean_book) -> None:
    from domain.chunking.fragment import Fragment
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )
    from infrastructure.persistence.postgres.repositories.note_repository import (
        NoteRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              divisions=[Division(path="1", role="content")])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])
    FragmentRepository().save_many([Fragment(
        book_id=999999, path="1.f1", division_path="1", work_key="probe|anon",
        global_order=0, text="t", type="paragraph", role="content", voice="author",
        language="en", fts_config="english", word_count=1)])
    NoteRepository().save_many(999999, [
        Note(id="n1", label="[1]", text="See Book II.", references=["1.f1"])])

    [back] = NoteRepository().get_many(999999)
    assert back.id == "n1"
    assert back.references == ["1.f1"]


@pytest.mark.live
def test_a_reference_to_a_missing_fragment_is_dropped_not_fatal(clean_book) -> None:
    """The parser links a footnote to the paragraph that called it; chunking
    then merges paragraphs into fragments, so a call site can land in no
    fragment at all. That must not fail the ingestion."""
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.connection import connect
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    from infrastructure.persistence.postgres.repositories.note_repository import (
        NoteRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              divisions=[Division(path="1", role="content")])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])

    NoteRepository().save_many(999999, [
        Note(id="n1", label="[1]", text="orphan", references=["1.f404"])])

    with connect() as connection:
        notes = connection.execute(
            "SELECT count(*) FROM note WHERE book_id = 999999").fetchone()[0]
        references = connection.execute(
            "SELECT count(*) FROM note_reference WHERE book_id = 999999").fetchone()[0]
    assert notes == 1, "the note itself is kept"
    assert references == 0, "the dangling reference is dropped"
