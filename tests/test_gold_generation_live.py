"""Gold generation against the real corpus. Skips when there is no Postgres.

The stopword split is measured, not guessed: the numbers below are the ones the
hand-written gold set actually produces, and the cut at 0.35 sits in an
eleven-point gap between the two classes.
"""
from __future__ import annotations

import pytest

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
