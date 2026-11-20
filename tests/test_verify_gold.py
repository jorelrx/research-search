"""The anchor checks that need a corpus, driven by an in-memory fake.

`tests/test_gold_set.py` already covers the structural shape of the gold set —
unique ids, known kinds, one expectation per query. What it says it cannot do
is confirm that an anchor still holds against the books actually ingested, and
that is what `tools/verify_gold.py` exists for.

The `Corpus` port is what makes these tests run without Postgres: the fake
below answers the same four questions the real repository answers.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from gold import covered_books as gold_covered_books
from verify_gold import (
    Problem, PostgresCorpus, anchor_problems, corpus_problems, exit_code,
)


def corpus_or_skip() -> PostgresCorpus:
    """The adapter tests need the acervo up; skip rather than fail without it."""
    corpus = PostgresCorpus()
    try:
        books = corpus.books()
    except Exception as error:                                     # noqa: BLE001
        pytest.skip(f"no Postgres: {error}")
    if not books:
        pytest.skip("acervo is empty")
    return corpus


class FakeCorpus:
    """Implements verify_gold.Corpus over dictionaries."""

    def __init__(self, texts: dict[int, list[str]] | None = None,
                 titles: dict[int, list[str]] | None = None,
                 paths: set[str] | None = None) -> None:
        self._texts = texts or {}
        self._titles = titles or {}
        self._paths = paths or set()

    def books(self) -> set[int]:
        return set(self._texts) | set(self._titles)

    def books_containing(self, text: str) -> set[int]:
        return {book for book, fragments in self._texts.items()
                if any(text.casefold() in fragment.casefold() for fragment in fragments)}

    def divisions_titled(self, book_id: int, title: str) -> int:
        return sum(1 for candidate in self._titles.get(book_id, [])
                   if candidate.casefold() == title.casefold())

    def missing_paths(self, keys: list[str]) -> list[str]:
        return [key for key in keys if key not in self._paths]


def gold(*queries: dict) -> list[dict]:
    return list(queries)


def test_contains_occurring_in_two_books_warns_and_names_them() -> None:
    """Harmless across four books; across a hundred it scores the wrong one."""
    corpus = FakeCorpus(texts={11: ["a mad tea-party"], 12: ["a mad tea-party again"]})
    queries = gold({"id": "ph-shared", "kind": "phrase",
                    "question": "a mad tea-party",
                    "expect": {"contains": "a mad tea-party"}})

    problems = anchor_problems(queries, corpus)

    assert [p.severity for p in problems] == ["warning"]
    assert "11" in problems[0].message and "12" in problems[0].message


def test_division_that_resolves_to_nothing_is_an_error() -> None:
    corpus = FakeCorpus(titles={55752: ["A promessa"]})
    queries = gold({"id": "nt-renamed", "kind": "thematic_native",
                    "question": "a promessa que a mae fez",
                    "expect": {"division": [55752, "O aggregado"]}})

    problems = anchor_problems(queries, corpus)

    assert [(p.check, p.severity) for p in problems] == [("division", "error")]


def test_division_matching_two_chapters_warns_that_it_accepts_both() -> None:
    """Dom Casmurro really has two chapters called `Olhos de ressaca`."""
    corpus = FakeCorpus(titles={55752: ["Olhos de ressaca", "Olhos de ressaca"]})
    queries = gold({"id": "nt-olhos-ressaca", "kind": "thematic_native",
                    "question": "os olhos dela eram comparados a ressaca do mar",
                    "expect": {"division": [55752, "Olhos de ressaca"]}})

    problems = anchor_problems(queries, corpus)

    assert [(p.check, p.severity) for p in problems] == [("division", "warning")]
    assert "2" in problems[0].message


def test_paths_that_no_longer_exist_are_reported_by_name() -> None:
    """Re-chunking renumbers fragments, so a path is the most fragile anchor."""
    corpus = FakeCorpus(paths={"1656:2.f1"})
    queries = gold({"id": "th-unexamined", "kind": "thematic_native",
                    "question": "the unexamined life is not worth living",
                    "expect": {"paths": ["1656:2.f1", "1656:2.f99"]}})

    problems = anchor_problems(queries, corpus)

    assert [(p.check, p.severity) for p in problems] == [("paths", "error")]
    assert "1656:2.f99" in problems[0].message
    assert "1656:2.f1" not in problems[0].message.replace("1656:2.f99", "")


def test_a_gold_set_whose_anchors_all_hold_reports_nothing() -> None:
    corpus = FakeCorpus(texts={11: ["curiouser and curiouser"]},
                        titles={55752: ["A promessa"]},
                        paths={"1656:2.f1"})
    queries = gold(
        {"id": "ph-ok", "kind": "phrase", "question": "curiouser",
         "expect": {"contains": "Curiouser and curiouser"}},
        {"id": "nt-ok", "kind": "thematic_native", "question": "a promessa",
         "expect": {"division": [55752, "A promessa"]}},
        {"id": "pa-ok", "kind": "thematic_native", "question": "socrates",
         "expect": {"paths": ["1656:2.f1"]}},
    )

    assert anchor_problems(queries, corpus) == []


@pytest.mark.live
def test_postgres_corpus_finds_a_literal_that_is_in_the_acervo() -> None:
    corpus = corpus_or_skip()

    assert corpus.books_containing("Curiouser and curiouser") == {11}


@pytest.mark.live
def test_postgres_corpus_matches_across_typographic_quotes() -> None:
    """The corpus prints `We’re`; a keyboard produces `We're`."""
    corpus = corpus_or_skip()

    straight = corpus.books_containing("I'm not myself")
    typographic = corpus.books_containing("I’m not myself")

    assert straight == typographic != set()


@pytest.mark.live
def test_postgres_corpus_separates_present_paths_from_gone_ones() -> None:
    """A tuple-valued ANY() is not accepted by Postgres — only a live query catches it."""
    corpus = corpus_or_skip()
    if 11 not in corpus.books():
        pytest.skip("Alice not ingested")
    real = corpus.missing_paths(["11:1.f1"])
    if real:
        pytest.skip("11:1.f1 is not a path in this chunking")

    assert corpus.missing_paths(["11:1.f1", "11:9.f999"]) == ["11:9.f999"]


@pytest.mark.live
def test_postgres_corpus_counts_repeated_division_titles() -> None:
    corpus = corpus_or_skip()
    if 55752 not in corpus.books():
        pytest.skip("Dom Casmurro not ingested")

    assert corpus.divisions_titled(55752, "Olhos de ressaca") == 2


def test_a_book_the_gold_set_names_but_the_acervo_lacks_is_an_error() -> None:
    """Every question about that book is a guaranteed miss, not a retrieval one."""
    corpus = FakeCorpus(texts={11: ["curiouser"]})
    covered = {11, 1656}

    problems = corpus_problems(covered, corpus)

    assert [(p.check, p.severity) for p in problems] == [("corpus", "error")]
    assert "1656" in problems[0].message


def test_extra_books_in_the_acervo_are_only_a_warning() -> None:
    """Distractors are legitimate — measuring against a bigger corpus is the point."""
    corpus = FakeCorpus(texts={11: ["curiouser"], 2000: ["en un lugar de la mancha"]})
    covered = {11}

    problems = corpus_problems(covered, corpus)

    assert [(p.check, p.severity) for p in problems] == [("corpus", "warning")]
    assert "2000" in problems[0].message


def test_warnings_alone_do_not_fail_the_command() -> None:
    """A loose anchor is worth seeing in CI, not worth breaking the build over."""
    warnings = [Problem("nt-olhos-ressaca", "division", "warning", "2 divisions")]

    assert exit_code(warnings) == 0
    assert exit_code(warnings + [Problem("x", "contains", "error", "gone")]) == 1


def test_a_book_with_an_empty_gold_file_is_still_reported_as_uncovered(
        tmp_path: Path) -> None:
    """A `queries: []` placeholder must warn exactly like no file existed —
    the whole point of deriving coverage from disk is that a stub cannot make
    a book quietly leave the work queue."""
    (tmp_path / "2000.json").write_text(
        json.dumps({"book": 2000, "title": "Stub", "language": "es",
                    "queries": []}),
        encoding="utf-8")
    covered = gold_covered_books(tmp_path)
    corpus = FakeCorpus(texts={2000: ["placeholder text"]})

    problems = corpus_problems(covered, corpus)

    assert [(p.check, p.severity) for p in problems] == [("corpus", "warning")]
    assert "2000" in problems[0].message


def test_contains_that_occurs_nowhere_is_an_error() -> None:
    corpus = FakeCorpus(texts={11: ["the queen of hearts made some tarts"]})
    queries = gold({"id": "ph-missing", "kind": "phrase",
                    "question": "off with her head",
                    "expect": {"contains": "off with her head"}})

    problems = anchor_problems(queries, corpus)

    assert [p.query_id for p in problems] == ["ph-missing"]
    assert problems[0].severity == "error"
    assert problems[0].check == "contains"
