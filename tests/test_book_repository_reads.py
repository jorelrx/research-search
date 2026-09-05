"""The read paths must match the new projection, and the tree must carry
what the book printed: its own table of contents and its illustrations."""
from __future__ import annotations

import pytest


@pytest.mark.live
def test_divisions_carry_paragraph_count_and_no_provenance(clean_book) -> None:
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division, TocEntry
    from domain.parsing.paragraph import Paragraph
    from infrastructure.persistence.postgres.connection import connect
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )

    structure = BookStructure(
        id=999999, title="Probe", languages=["en"],
        original_toc=[TocEntry(title="Chapter I", anchor="c1", level=1)],
        divisions=[Division(path="1", title="Chapter I", role="content", type="chapter",
                            depth=0,
                            paragraphs=[Paragraph(number=1, path="1.p1", text="a"),
                                        Paragraph(number=2, path="1.p2", text="b")])],
    )
    repository = BookRepository()
    repository.save(Book.from_structure(structure))
    repository.save_structure(structure, [])

    with connect() as connection:
        row = connection.execute(
            "SELECT paragraph_count, role, type FROM division"
            " WHERE book_id = 999999 AND path = '1'").fetchone()
        toc = connection.execute(
            "SELECT position, title, anchor, level FROM book_toc_entry"
            " WHERE book_id = 999999 ORDER BY position").fetchall()
        columns = {r[0] for r in connection.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'division'").fetchall()}

    assert row == (2, "content", "chapter")
    assert toc == [(0, "Chapter I", "c1", 1)]
    assert not ({"origin", "synthetic", "confidence"} & columns)


@pytest.mark.live
def test_an_unrecognised_division_type_is_null_not_empty(clean_book) -> None:
    """`division_type_of` returns '' when it does not recognise the label;
    '' is not a type, and the foreign key would refuse it."""
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure, Division
    from infrastructure.persistence.postgres.connection import connect
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )

    structure = BookStructure(
        id=999999, title="Probe", languages=["en"],
        divisions=[Division(path="1", title="Untitled", role="content", type="")])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])

    with connect() as connection:
        value = connection.execute(
            "SELECT type FROM division WHERE book_id = 999999 AND path = '1'").fetchone()[0]
    assert value is None


@pytest.mark.live
def test_metadata_for_reads_subjects_and_languages_by_join(clean_book) -> None:
    from domain.documents.book import Book
    from domain.parsing.book_structure import Author, BookStructure
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )

    structure = BookStructure(
        id=999999, title="Probe", languages=["en"], authors=[Author(name="Plato")],
        subjects=["Ethics", "Stoics"])
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])

    metadata = BookRepository().metadata_for(999999)
    assert metadata is not None
    assert sorted(metadata.subjects) == ["Ethics", "Stoics"]
    assert metadata.languages == ["en"]
    assert metadata.authors == ["Plato"]


@pytest.mark.live
def test_get_returns_the_new_scalars(clean_book) -> None:
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              media_type="Text", downloads=42, copyright=False)
    BookRepository().save(Book.from_structure(structure))

    book = BookRepository().get(999999)
    assert book is not None
    assert book.media_type == "Text"
    assert book.download_count == 42
    assert book.copyright is False
