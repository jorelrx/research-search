"""Footnotes are parsed and were never stored.

`collect_footnotes` runs at gutenberg_parser.py:256 and the result sits on
`BookStructure.footnotes`, but nothing called `NoteRepository.save_many` — so
the `note` table was always empty, and the "cited notes" half of the
Neighborhood expansion never returned anything.

`note_reference` is built from `fragment_mark`, not from `Note.references`
(paragraph paths): the parser numbers paragraphs `{division}.p{i}` while
`ChunkBook` numbers fragments `{division}.f{index}` independently, so a
paragraph path can never equal a fragment path. `ChunkBook._marks_from`
already copies each paragraph's `type="note"` call-site marks onto whichever
fragment absorbed that paragraph, and `FragmentRepository.save_many` already
persists those into `fragment_mark` (`type='note'`, `value=<note_id>`,
`path=<fragment_path>`) before `NoteRepository.save_many` runs — so these
tests build that same real shape (a fragment carrying a `type="note"` mark)
rather than a paragraph-path string that never matched anything.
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
        voice="author", language="en", fts_config="english", word_count=2,
        marks=[{"word_offset": 0, "type": "note", "value": "n1"}])])

    NoteRepository().save_many(999999, [
        Note(id="n1", label="[1]", text="See Book II.")])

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
        language="en", fts_config="english", word_count=1,
        marks=[{"word_offset": 0, "type": "note", "value": "n1"}])])
    NoteRepository().save_many(999999, [
        Note(id="n1", label="[1]", text="See Book II.")])

    [back] = NoteRepository().get_many(999999)
    assert back.id == "n1"
    assert back.references == ["1.f1"]


@pytest.mark.live
def test_a_note_with_no_matching_mark_is_dropped_not_fatal(clean_book) -> None:
    """A footnote whose call site never made it into any fragment's marks
    (e.g. the paragraph it called from was boilerplate-stripped) must not
    fail the ingestion — the note itself is still kept, just uncited."""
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
        Note(id="n1", label="[1]", text="orphan")])

    with connect() as connection:
        notes = connection.execute(
            "SELECT count(*) FROM note WHERE book_id = 999999").fetchone()[0]
        references = connection.execute(
            "SELECT count(*) FROM note_reference WHERE book_id = 999999").fetchone()[0]
    assert notes == 1, "the note itself is kept"
    assert references == 0, "no fragment_mark row cites it, so no reference"
