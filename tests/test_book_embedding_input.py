"""What a book is embedded as decides what `/books/search` can find.

The author's name is in the text on purpose: it is why `q=plato` finds The
Republic without any author filter.
"""
from __future__ import annotations

from domain.documents.book_embedding_input import book_embedding_text


def test_title_author_and_subjects_are_all_present() -> None:
    text = book_embedding_text(
        "Meditations", "", ["Marcus Aurelius"],
        ["Ethics", "Stoics", "Conduct of life"])
    assert "Meditations" in text
    assert "Marcus Aurelius" in text
    assert "Ethics" in text
    assert "Stoics" in text


def test_subjects_are_joined_readably() -> None:
    text = book_embedding_text("T", "", [], ["Ethics", "Stoics"])
    assert "Ethics; Stoics" in text


def test_subtitle_follows_the_title_on_the_same_line() -> None:
    text = book_embedding_text("Republic", "On Justice", ["Plato"], [])
    assert text.splitlines()[0] == "Republic: On Justice"


def test_empty_parts_leave_no_blank_lines() -> None:
    """A book with no subjects must not embed a trailing empty line — the
    embedder would see a dangling separator and nothing after it."""
    text = book_embedding_text("Alone", "", [], [])
    assert text == "Alone"


def test_missing_everything_is_not_an_error() -> None:
    assert book_embedding_text("", "", [], []) == ""
