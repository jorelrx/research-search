"""Building a gold entry and merging it into a book's file.

The merge is additive and idempotent by contract: `tools/gold.py` raises
GoldError on a duplicate id, and a second run over the same book must not
produce one.
"""
from __future__ import annotations

import gold_file


def test_the_question_is_the_expectation() -> None:
    """True of all 49 hand-written questions of these three kinds."""
    built = gold_file.entry("phrase", "the unexamined life is not worth living", 1656)

    assert built["question"] == built["expect"]["contains"]


def test_the_entry_carries_the_generated_source() -> None:
    built = gold_file.entry("phrase", "some sentence from the book here", 1656)

    assert built["source"] == "generated"
    assert "baseline" not in built, "baseline marks the 48 original questions only"


def test_the_id_names_kind_book_and_text() -> None:
    built = gold_file.entry("rare_term", "Carnuntum", 2680)

    assert built["id"] == "rt-2680-carnuntum"


def test_each_kind_has_its_own_prefix() -> None:
    assert gold_file.entry("phrase", "a b c d e", 11)["id"].startswith("ph-")
    assert gold_file.entry("phrase_stopword", "a b c d e", 11)["id"].startswith("st-")
    assert gold_file.entry("rare_term", "Gryphon", 11)["id"].startswith("rt-")


def test_the_entry_anchors_the_book() -> None:
    built = gold_file.entry("phrase", "some sentence from the book here", 2680)

    assert built["anchor_books"] == [2680]
    assert built["kind"] == "phrase"


def test_a_long_sentence_gives_a_bounded_id() -> None:
    text = " ".join(["word"] * 16)

    built = gold_file.entry("phrase", text, 11)

    assert len(built["id"]) <= 60, "an unbounded id makes the file unreadable"


def test_merge_appends_without_touching_what_is_there() -> None:
    existing = {"book": 11, "queries": [{"id": "ph-old", "expect": {"contains": "old"}}]}
    new = [gold_file.entry("phrase", "a brand new sentence from the book", 11)]

    merged, added = gold_file.merge(existing, new)

    assert merged["queries"][0] == existing["queries"][0]
    assert len(merged["queries"]) == 2
    assert added == new


def test_merge_drops_a_duplicate_id() -> None:
    entry = gold_file.entry("phrase", "a brand new sentence from the book", 11)
    existing = {"book": 11, "queries": [entry]}

    merged, added = gold_file.merge(existing, [dict(entry)])

    assert added == []
    assert len(merged["queries"]) == 1


def test_merge_drops_a_duplicate_literal_under_a_different_id() -> None:
    """Same string, hand-written earlier under another id — still a duplicate."""
    existing = {"book": 11, "queries": [
        {"id": "ph-hand-written", "kind": "phrase", "question": "the very same words",
         "expect": {"contains": "the very same words"}},
    ]}
    new = [gold_file.entry("phrase", "the very same words", 11)]

    merged, added = gold_file.merge(existing, new)

    assert added == []
    assert len(merged["queries"]) == 1


def test_merge_drops_a_duplicate_inside_the_same_batch() -> None:
    entry = gold_file.entry("phrase", "a brand new sentence from the book", 11)
    existing = {"book": 11, "queries": []}

    merged, added = gold_file.merge(existing, [entry, dict(entry)])

    assert len(added) == 1
    assert len(merged["queries"]) == 1


def test_an_empty_file_carries_what_the_loader_requires() -> None:
    """`tools/gold.py::load_by_book` reads book, title and queries; `language`
    is read by nothing yet and is written for the reader."""
    built = gold_file.empty(34901, "On Liberty", "en")

    assert built == {"book": 34901, "title": "On Liberty",
                     "language": "en", "queries": []}
