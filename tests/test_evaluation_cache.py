"""The ablation cache must not survive a change to the corpus it measured.

`tools/evaluate.py` queries each strategy once per question and caches the full
ranking, because a capture pass costs minutes. That cache is keyed by question
id alone, so ingesting a book leaves it looking perfectly valid while every
ranking in it describes an index that no longer exists — the harness would then
report numbers for a corpus nobody has. Nothing errors; the conclusion is just
quietly wrong.

So a capture carries the fingerprint of the corpus it saw, and reuse is decided
per entry: same corpus and same question text, or capture it again.
"""
from __future__ import annotations

import evaluate

CORPUS = {"11": 91, "1656": 34}
QUERIES = [
    {"id": "a", "question": "who stole the tarts?"},
    {"id": "b", "question": "the unexamined life"},
]


def _cache(corpus: dict, entries: dict) -> dict:
    return {
        "corpus": corpus,
        "questions": {
            qid: {"question": text, "rankings": {"dense": [[11, "1.f1", 0.5]]}}
            for qid, text in entries.items()
        },
    }


def test_reuses_every_entry_when_nothing_changed() -> None:
    cache = _cache(CORPUS, {"a": QUERIES[0]["question"], "b": QUERIES[1]["question"]})

    assert set(evaluate.reusable(cache, CORPUS, QUERIES)) == {"a", "b"}


def test_discards_everything_when_a_book_was_ingested() -> None:
    """The whole index changed: every cached ranking is about another corpus."""
    cache = _cache(CORPUS, {"a": QUERIES[0]["question"], "b": QUERIES[1]["question"]})
    grown = {**CORPUS, "55752": 225}

    assert evaluate.reusable(cache, grown, QUERIES) == {}


def test_discards_everything_when_a_book_was_reingested() -> None:
    """Same books, different fragment counts — re-chunked, so re-capture."""
    cache = _cache(CORPUS, {"a": QUERIES[0]["question"], "b": QUERIES[1]["question"]})

    assert evaluate.reusable(cache, {"11": 95, "1656": 34}, QUERIES) == {}


def test_captures_only_the_question_that_is_new() -> None:
    """Growing the gold set must not cost a full capture pass."""
    cache = _cache(CORPUS, {"a": QUERIES[0]["question"]})

    assert set(evaluate.reusable(cache, CORPUS, QUERIES)) == {"a"}


def test_rewording_a_question_invalidates_only_that_entry() -> None:
    """The id is stable but the ranking belongs to the old wording."""
    cache = _cache(CORPUS, {"a": "an older wording", "b": QUERIES[1]["question"]})

    assert set(evaluate.reusable(cache, CORPUS, QUERIES)) == {"b"}


def test_treats_a_pre_fingerprint_cache_as_stale() -> None:
    """The flat `{id: rankings}` format carries no corpus — it cannot be trusted."""
    legacy = {"a": {"dense": [[11, "1.f1", 0.5]]}, "b": {"dense": []}}

    assert evaluate.reusable(legacy, CORPUS, QUERIES) == {}


def test_returns_the_rankings_themselves_not_just_the_ids() -> None:
    cache = _cache(CORPUS, {"a": QUERIES[0]["question"]})

    assert evaluate.reusable(cache, CORPUS, QUERIES)["a"] == {
        "dense": [[11, "1.f1", 0.5]]
    }
