"""Gold generation against the real corpus. Skips when there is no Postgres.

The stopword split is measured, not guessed: the numbers below are the ones the
hand-written gold set actually produces, and the cut at 0.35 sits in an
eleven-point gap between the two classes.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

import verify_gold


def _corpus_or_skip() -> verify_gold.PostgresCorpus:
    corpus = verify_gold.PostgresCorpus()
    try:
        if not corpus.books():
            pytest.skip("no book ingested")
    except Exception as error:                          # noqa: BLE001
        pytest.skip(f"no Postgres: {error}")
    return corpus


@pytest.mark.parametrize("text, config, words, lexemes", [
    ("If it be not fitting, do it not", "english", 8, 1),
    ("There is nothing that is new", "english", 6, 2),
    ("the unexamined life is not worth living", "english", 7, 4),
    ("Our life is a warfare, and a mere pilgrimage", "english", 9, 4),
    ("o que e que voce tem", "portuguese", 6, 1),
])
def test_the_dictionary_separates_the_two_phrase_kinds(
        text: str, config: str, words: int, lexemes: int) -> None:
    corpus = _corpus_or_skip()

    assert corpus.lexeme_count(text, config) == lexemes
    assert len(text.split()) == words


def test_nothing_it_generates_can_fail_the_verifier() -> None:
    """The point of the whole design: generation enters through the verifier's
    own door, so `python tools/verify_gold.py` cannot reject what comes out —
    warnings included, since an ambiguous literal measures luck, not retrieval."""
    import generate_gold
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )

    corpus = _corpus_or_skip()
    book_id = sorted(corpus.books())[0]
    fragments = FragmentRepository().for_book(book_id)

    entries = generate_gold.generate(
        book_id, corpus, fragments,
        wanted={"phrase": 2, "phrase_stopword": 1, "rare_term": 2})

    assert entries, "a real book must yield at least one question"
    assert verify_gold.anchor_problems(entries, corpus) == []


def test_every_generated_literal_is_unique_to_its_book() -> None:
    import generate_gold
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )

    corpus = _corpus_or_skip()
    book_id = sorted(corpus.books())[0]
    fragments = FragmentRepository().for_book(book_id)

    entries = generate_gold.generate(
        book_id, corpus, fragments,
        wanted={"phrase": 2, "phrase_stopword": 0, "rare_term": 2})

    for built in entries:
        assert corpus.books_containing(built["expect"]["contains"]) == {book_id}


def test_the_stopword_kind_is_assigned_by_the_dictionary() -> None:
    import generate_gold
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )

    corpus = _corpus_or_skip()
    book_id = sorted(corpus.books())[0]
    fragments = FragmentRepository().for_book(book_id)
    config = next((f.fts_config for f in fragments if f.indexable), "simple")

    entries = generate_gold.generate(
        book_id, corpus, fragments,
        wanted={"phrase": 3, "phrase_stopword": 3, "rare_term": 0})

    for built in entries:
        text = built["expect"]["contains"]
        ratio = corpus.lexeme_count(text, config) / len(text.split())
        if built["kind"] == "phrase_stopword":
            assert ratio <= generate_gold.STOPWORD_RATIO
        else:
            assert ratio > generate_gold.STOPWORD_RATIO
