"""`generate_gold.generate()` against a fake corpus — no Postgres involved.

`tests/test_gold_generation_live.py` covers the correctness guarantee (nothing
generated can fail the verifier) against the real acervo. What is pinned here
is the SELECTION behaviour that guarantee is silent about: which of several
equally-valid candidates gets chosen. A fake corpus that accepts every
literal as unique makes that choice deterministic and independent of whatever
books happen to be ingested.
"""
from __future__ import annotations

import generate_gold

from domain.chunking.fragment import Fragment


def _fragment(text: str, order: int = 0) -> Fragment:
    return Fragment(
        book_id=1, path=f"1.f{order}", work_key="fake|book",
        global_order=order, text=text, role="content", indexable=True,
        word_count=len(text.split()),
    )


class _AcceptAllCorpus:
    """Every literal is unique to the book — isolates the spread logic from
    the uniqueness gate, which is `_unique_to`'s job and is covered live."""

    def books(self) -> set[int]:
        return {1}

    def books_containing(self, text: str) -> set[int]:
        return {1}

    def lexeme_count(self, text: str, fts_config: str) -> int:
        return len(text.split())

    def divisions_titled(self, book_id: int, title: str) -> int:
        return 0

    def missing_paths(self, keys: list[str]) -> list[str]:
        return []


def _hapax_terms(n: int) -> list[str]:
    """`n` distinct, alphabetically ascending, each-appears-once terms.

    All tie on count == 1, so `term_candidates`'s sort falls through to
    alphabetical order for every one of them — the exact condition that made
    the un-spread walk always land on the first letters of the book.
    """
    return [f"Word{chr(97 + i // 26)}{chr(97 + i % 26)}" for i in range(n)]


def test_rare_term_picks_are_spread_not_the_first_hapaxes_alphabetically() -> None:
    terms = _hapax_terms(60)
    fragments = [_fragment(" ".join(terms))]
    corpus = _AcceptAllCorpus()

    entries = generate_gold.generate(
        book_id=1, corpus=corpus, fragments=fragments,
        wanted={"phrase": 0, "phrase_stopword": 0, "rare_term": 3})

    picked = [e["expect"]["contains"] for e in entries]

    # The pre-fix walk (consume front-to-back, break at quota) would have
    # returned exactly the first 3 of the alphabetically-sorted pool.
    assert picked != terms[:3]
    # `spread` over 60 rarity-ordered survivors picking 3 lands on indices
    # 10, 30 and 50 — see gold_candidates.spread's own tests for the formula.
    assert picked == [terms[10], terms[30], terms[50]]


def test_rare_term_pool_is_evaluated_whole_not_abandoned_at_first_gap() -> None:
    """A term that fails the uniqueness gate must not stall the walk: the
    fix evaluates the whole rarity-ordered budget before picking, rather
    than stopping the count-then-break the moment one candidate is rejected
    early in the pool."""
    terms = _hapax_terms(60)
    fragments = [_fragment(" ".join(terms))]

    class _RejectFirstTen:
        def books(self) -> set[int]:
            return {1}

        def books_containing(self, text: str) -> set[int]:
            return set() if text in terms[:10] else {1}

        def lexeme_count(self, text: str, fts_config: str) -> int:
            return len(text.split())

        def divisions_titled(self, book_id: int, title: str) -> int:
            return 0

        def missing_paths(self, keys: list[str]) -> list[str]:
            return []

    entries = generate_gold.generate(
        book_id=1, corpus=_RejectFirstTen(), fragments=fragments,
        wanted={"phrase": 0, "phrase_stopword": 0, "rare_term": 3})

    assert len(entries) == 3
    picked = [e["expect"]["contains"] for e in entries]
    assert not any(term in terms[:10] for term in picked)
