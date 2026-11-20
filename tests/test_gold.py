"""The loader is the only module that knows the gold set's shape on disk.

Every check it makes is one that would otherwise surface as a silently wrong
score: a duplicate id drops a question, a `book` field that disagrees with its
filename attributes questions to the wrong book, an unknown `kind` produces a
column no report knows how to render.

These tests write their own files, so they say nothing about the real gold set
— `tests/test_gold_migration.py` covers that.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import gold


def write(directory: Path, book_id: int, queries: list[dict], **overrides) -> None:
    payload = {
        "book": overrides.get("book", book_id),
        "title": overrides.get("title", f"Book {book_id}"),
        "language": overrides.get("language", "en"),
        "queries": queries,
    }
    (directory / f"{book_id}.json").write_text(
        json.dumps(payload), encoding="utf-8")


def query(query_id: str, kind: str = "phrase") -> dict:
    return {
        "id": query_id,
        "kind": kind,
        "question": "a question",
        "expect": {"contains": "a literal"},
        "anchor_books": [11],
        "source": "hand",
    }


def test_load_all_concatenates_in_book_order(tmp_path: Path) -> None:
    write(tmp_path, 1656, [query("b-one"), query("b-two")])
    write(tmp_path, 11, [query("a-one")])

    assert [q["id"] for q in gold.load_all(tmp_path)] == ["a-one", "b-one", "b-two"]


def test_load_by_book_keeps_the_metadata(tmp_path: Path) -> None:
    write(tmp_path, 22622, [query("x")], title="Aves Migradoras", language="pt")

    book = gold.load_by_book(tmp_path)[22622]

    assert book.id == 22622
    assert book.title == "Aves Migradoras"
    assert book.language == "pt"
    assert [q["id"] for q in book.queries] == ["x"]


def test_covered_books_is_the_files_that_exist(tmp_path: Path) -> None:
    write(tmp_path, 11, [query("a")])
    write(tmp_path, 2680, [query("b")])

    assert gold.covered_books(tmp_path) == {11, 2680}


def test_an_id_used_in_two_books_is_refused(tmp_path: Path) -> None:
    """The whole reason the loader exists: `evaluate.py` keys per-query dicts by
    id, so the second occurrence overwrites the first and one question silently
    stops being measured."""
    write(tmp_path, 11, [query("shared")])
    write(tmp_path, 1656, [query("shared")])

    with pytest.raises(gold.GoldError, match="shared"):
        gold.load_all(tmp_path)


def test_a_book_field_disagreeing_with_the_filename_is_refused(tmp_path: Path) -> None:
    write(tmp_path, 11, [query("a")], book=99)

    with pytest.raises(gold.GoldError, match="11"):
        gold.load_all(tmp_path)


def test_an_unknown_kind_is_refused(tmp_path: Path) -> None:
    write(tmp_path, 11, [query("a", kind="vibes")])

    with pytest.raises(gold.GoldError, match="vibes"):
        gold.load_all(tmp_path)


def test_a_filename_that_is_not_a_book_id_is_refused(tmp_path: Path) -> None:
    (tmp_path / "notes.json").write_text("{}", encoding="utf-8")

    with pytest.raises(gold.GoldError, match="notes.json"):
        gold.load_all(tmp_path)


def test_an_empty_directory_is_not_an_error(tmp_path: Path) -> None:
    """A fresh checkout with no books covered yet is a state, not a defect."""
    assert gold.load_all(tmp_path) == []
    assert gold.covered_books(tmp_path) == set()


def test_a_missing_gold_directory_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(gold.GoldError, match="directory"):
        gold.load_all(tmp_path / "missing")


def test_evaluation_requires_at_least_one_question(tmp_path: Path) -> None:
    with pytest.raises(gold.GoldError, match="no questions"):
        gold.load_required(tmp_path)


def test_a_gold_file_with_no_questions_does_not_count_as_covered(
        tmp_path: Path) -> None:
    """A placeholder stub — a file dropped mid-authoring, before any question
    was written — must behave exactly like no file at all. Otherwise it is
    excluded from `uncovered` (a file exists) without ever entering `measured`
    (there is nothing to score), and the book vanishes from every report."""
    write(tmp_path, 2680, [])
    write(tmp_path, 11, [query("a")])

    assert gold.covered_books(tmp_path) == {11}


def test_covered_from_an_already_loaded_mapping_agrees_with_covered_books(
        tmp_path: Path) -> None:
    write(tmp_path, 2680, [])
    write(tmp_path, 11, [query("a")])

    assert gold.covered(gold.load_by_book(tmp_path)) == {11}
