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


def test_equal_counts_do_not_hide_a_change_in_fragment_content(monkeypatch):
    from contextlib import contextmanager
    from infrastructure.persistence.postgres import connection

    class Cursor:
        def __init__(self, content):
            self.content = content

        def execute(self, sql):
            self.sql = sql

        def fetchall(self):
            if "md5" in self.sql:
                return [(11, 91, self.content, "2026-11-15")]
            return [(11, 91)]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    content = ["first-text"]

    @contextmanager
    def connect():
        class Connection:
            def cursor(self):
                return Cursor(content[0])
        yield Connection()

    monkeypatch.setattr(connection, "connect", connect)
    before = evaluate.corpus_fingerprint()
    content[0] = "changed-text"
    after = evaluate.corpus_fingerprint()
    assert before != after


def test_rerank_cache_key_follows_the_reranker_config(tmp_path, monkeypatch) -> None:
    """A score cached under one reranker configuration is never reused under
    another: changing the length, precision, batch or candidates re-scores."""
    from infrastructure.config.settings import settings

    class Fake:
        def score(self, question, texts):
            return [0.5 for _ in texts]

    def caching():
        reranker = evaluate.CachingReranker(tmp_path / "rerank.json")
        reranker._model = Fake()
        return reranker

    for name in ("RERANK_MAX_LENGTH", "RERANK_CANDIDATES", "RERANK_PRECISION",
                 "RERANK_BATCH", "RERANKER_MODEL"):
        monkeypatch.delenv(name, raising=False)
    try:
        monkeypatch.setenv("RERANK_MAX_LENGTH", "1024")
        settings.cache_clear()
        first = caching()
        first.score("who stole the tarts?", ["the knave", "the queen"])
        assert first.computed == 2
        again = caching()
        again.score("who stole the tarts?", ["the knave", "the queen"])
        assert again.computed == 0

        monkeypatch.setenv("RERANK_MAX_LENGTH", "512")
        settings.cache_clear()
        shorter = caching()
        shorter.score("who stole the tarts?", ["the knave", "the queen"])
        assert shorter.computed > 0

        monkeypatch.setenv("RERANK_MAX_LENGTH", "1024")
        monkeypatch.setenv("RERANK_CANDIDATES", "7")
        settings.cache_clear()
        fewer = caching()
        fewer.score("who stole the tarts?", ["the knave", "the queen"])
        assert fewer.computed > 0
    finally:
        settings.cache_clear()
