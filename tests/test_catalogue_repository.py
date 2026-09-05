"""The catalogue Gutendex returns reaches Postgres as relations.

`bookshelves` was the biggest loss: measured over the 49 cached books it
accounts for 611 of 611 book-to-book edges, and every subject edge was already
a shelf edge (spec §2).
"""
from __future__ import annotations

import pytest

from infrastructure.persistence.postgres.repositories.book_repository import BookRepository


def test_category_prefix_becomes_the_kind() -> None:
    assert BookRepository._shelf_kind("Category: Philosophy & Ethics") == (
        "Philosophy & Ethics", "category")


def test_a_bare_shelf_is_named() -> None:
    assert BookRepository._shelf_kind("Harvard Classics") == ("Harvard Classics", "named")


def test_the_prefix_must_be_exact() -> None:
    """`Categorical imperative` is not a category shelf."""
    assert BookRepository._shelf_kind("Categorical imperative") == (
        "Categorical imperative", "named")


@pytest.mark.live
def test_shelves_subjects_and_languages_are_written(clean_book) -> None:
    from domain.parsing.book_structure import Author, BookStructure
    from infrastructure.persistence.postgres.connection import connect

    structure = BookStructure(
        id=999999, title="Probe", languages=["en", "la"],
        authors=[Author(name="Plato")],
        editors=[Author(name="Someone, Else")],
        subjects=["Justice -- Early works to 1800", "Classical literature"],
        shelves=["Category: Philosophy & Ethics", "Philosophy"],
        summaries=["A probe."],
        formats={"text/html": "https://example.invalid/1"},
    )
    repository = BookRepository()
    repository.save(__import__("domain.documents.book", fromlist=["Book"]).Book
                    .from_structure(structure))
    repository.save_structure(structure, [])

    with connect() as connection:
        shelves = {r[0] for r in connection.execute(
            "SELECT shelf FROM book_shelf WHERE book_id = 999999").fetchall()}
        kinds = dict(connection.execute("SELECT label, kind FROM shelf").fetchall())
        subjects = {r[0] for r in connection.execute(
            "SELECT subject FROM book_subject WHERE book_id = 999999").fetchall()}
        languages = connection.execute(
            "SELECT code, position FROM book_language WHERE book_id = 999999"
            " ORDER BY position").fetchall()
        summaries = connection.execute(
            "SELECT text FROM book_summary WHERE book_id = 999999").fetchall()
        formats = connection.execute(
            "SELECT mime, url FROM book_format WHERE book_id = 999999").fetchall()
        editors = connection.execute(
            "SELECT slug FROM book_author WHERE book_id = 999999"
            " AND contribution = 'editor'").fetchall()

    assert shelves == {"Philosophy & Ethics", "Philosophy"}
    assert kinds["Philosophy & Ethics"] == "category"
    assert kinds["Philosophy"] == "named"
    assert subjects == {"Justice -- Early works to 1800", "Classical literature"}
    assert [row[0] for row in languages] == ["en", "la"], "Gutendex order is preserved"
    assert summaries == [("A probe.",)]
    assert formats == [("text/html", "https://example.invalid/1")]
    assert editors == [("someone-else",)]


@pytest.mark.live
def test_an_unseeded_language_is_inserted_on_demand(clean_book) -> None:
    """`la` has no FTS dictionary; it must still not fail the foreign key."""
    from infrastructure.persistence.postgres.connection import connect
    with connect() as connection:
        config = connection.execute(
            "SELECT fts_config FROM language WHERE code = 'la'").fetchone()
    assert config == ("simple",)


@pytest.mark.live
def test_source_metadata_is_stored(clean_book) -> None:
    from domain.documents.book import Book
    from domain.parsing.book_structure import BookStructure
    from infrastructure.persistence.postgres.connection import connect

    structure = BookStructure(id=999999, title="Probe", languages=["en"],
                              source_metadata={"id": 999999, "download_count": 42})
    BookRepository().save(Book.from_structure(structure))
    BookRepository().save_structure(structure, [])

    with connect() as connection:
        raw = connection.execute(
            "SELECT source_metadata FROM book WHERE id = 999999").fetchone()[0]
    assert raw["download_count"] == 42
