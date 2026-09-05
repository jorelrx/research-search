"""Marks are rows, not JSONB.

`marks` has a fixed shape ({word_offset, type, value}) and `type` is a
three-value vocabulary — exactly the thing a table with a foreign key is for.
`structure` stays JSONB: lines/items/cells vary by paragraph type and are
always read whole.
"""
from __future__ import annotations

import pytest

from domain.chunking.fragment import Fragment


@pytest.mark.live
def test_marks_are_written_as_rows(clean_book) -> None:
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.connection import connect
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              divisions=[Division(path="1", role="content")])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])

    fragment = Fragment(
        book_id=999999, path="1.f1", division_path="1", work_key="probe|anon",
        global_order=0, text="Socrates spoke.", type="paragraph", role="content",
        voice="author", language="en", fts_config="english", word_count=2,
        marks=[{"word_offset": 1, "type": "page", "value": "327a"},
               {"word_offset": 2, "type": "note", "value": "n1"}])
    FragmentRepository().save_many([fragment])

    with connect() as connection:
        rows = connection.execute(
            "SELECT word_offset, type, value FROM fragment_mark"
            " WHERE book_id = 999999 AND path = '1.f1' ORDER BY word_offset").fetchall()
    assert rows == [(1, "page", "327a"), (2, "note", "n1")]


@pytest.mark.live
def test_marks_come_back_on_read(clean_book) -> None:
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              divisions=[Division(path="1", role="content")])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])
    FragmentRepository().save_many([Fragment(
        book_id=999999, path="1.f1", division_path="1", work_key="probe|anon",
        global_order=0, text="Socrates spoke.", type="paragraph", role="content",
        voice="author", language="en", fts_config="english", word_count=2,
        marks=[{"word_offset": 1, "type": "page", "value": "327a"}])])

    [back] = FragmentRepository().for_book(999999)
    assert back.marks == [{"word_offset": 1, "type": "page", "value": "327a"}]


@pytest.mark.live
def test_get_many_does_not_leak_marks_across_books(clean_book) -> None:
    """`_attach_marks` groups by `book_id` before matching on `path`.

    Two books sharing the same fragment path (`"1.f1"`) is the one shape that
    could make marks leak: `_marks_for_book` alone only distinguishes by path,
    so a `get_many` call spanning both books must still keep each fragment's
    marks scoped to its own book. `neighbours(book_id, ...)` takes a single
    `book_id` and can never see more than one book in a call, so this
    no-leakage guarantee only needs locking in here.
    """
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.connection import connect
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )

    def make_book(book_id: int, mark_value: str) -> None:
        structure = BookStructure(id=book_id, title="Probe", languages=["en"],
                                   divisions=[Division(path="1", role="content")])
        BookRepository().save(Book.from_structure(structure))
        BookRepository().save_structure(structure, [])
        FragmentRepository().save_many([Fragment(
            book_id=book_id, path="1.f1", division_path="1", work_key="probe|anon",
            global_order=0, text="Socrates spoke.", type="paragraph", role="content",
            voice="author", language="en", fts_config="english", word_count=2,
            marks=[{"word_offset": 1, "type": "page", "value": mark_value}])])

    with connect() as connection:
        connection.execute("DELETE FROM book WHERE id = 999998")
    try:
        make_book(999999, "book-A-page")
        make_book(999998, "book-B-page")

        fragments = FragmentRepository().get_many(["999999:1.f1", "999998:1.f1"])

        by_book = {fragment.book_id: fragment for fragment in fragments}
        assert by_book[999999].marks == [
            {"word_offset": 1, "type": "page", "value": "book-A-page"}]
        assert by_book[999998].marks == [
            {"word_offset": 1, "type": "page", "value": "book-B-page"}]
    finally:
        with connect() as connection:
            connection.execute("DELETE FROM book WHERE id = 999998")


@pytest.mark.live
def test_an_invalid_mark_type_is_refused(clean_book) -> None:
    """The vocabulary is Postgres', not a convention."""
    import psycopg
    from infrastructure.persistence.postgres.connection import connect

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with connect() as connection:
            connection.execute(
                "INSERT INTO mark_type (type) VALUES ('note') ON CONFLICT DO NOTHING")
            connection.execute(
                "INSERT INTO fragment_mark (book_id, path, word_offset, type, value)"
                " VALUES (999999, '1.f1', 0, 'marginalia', 'x')")


@pytest.mark.live
def test_a_fragment_pointing_at_no_division_is_refused(clean_book) -> None:
    """The structural foreign key of spec §6.4.

    `fragment.division_path` referenced nothing before; a chunker that emitted
    a path outside the tree produced a fragment no neighbour lookup could
    place, and nothing complained.
    """
    import psycopg
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              divisions=[Division(path="1", role="content")])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        FragmentRepository().save_many([Fragment(
            book_id=999999, path="9.f1", division_path="9",   # no division "9"
            work_key="probe|anon", global_order=0, text="orphan", type="paragraph",
            role="content", voice="author", language="en", fts_config="english",
            word_count=1)])


@pytest.mark.live
def test_an_invalid_role_is_refused(clean_book) -> None:
    """Vocabulary foreign keys cover division and fragment alike."""
    import psycopg
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              divisions=[Division(path="1", role="marginalia")])
    BookRepository().save(Book.from_structure(structure))

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        BookRepository().save_structure(structure, [])
