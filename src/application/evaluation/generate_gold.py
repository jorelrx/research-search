"""Generates literal gold questions for one book from the text the acervo holds.

Covers the three kinds that need no judgement about meaning (`phrase`,
`phrase_stopword`, `rare_term`), because for those the question IS a string of
the book. Every candidate is filtered through `GoldCorpus.books_containing`,
the same function the verifier uses, so a literal that occurs nowhere (the
verifier's error) or in several books (its warning) cannot reach the file.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from application.evaluation import gold_candidates as candidates
from application.evaluation import gold_file as gold_entries
from domain.chunking.fragment import Fragment
from domain.evaluation.ports import GoldCorpus, GoldFileStore

# Below this share of surviving lexemes a phrase is one the search's lexical
# half can barely see. Measured against the hand-written set: the stopword
# questions sit at 0.13-0.33 and the plain ones at 0.44-0.57.
STOPWORD_RATIO = 0.35

# How many corpus lookups to spend before giving up on a kind. Each is a full
# sequential scan over the book's indexable fragments — `books_containing`
# wraps the needle in `lower(translate(...))`, so the trigram index on the bare
# `text` column cannot cover it. The cap keeps a book with poor candidates from
# paying for that scan once per candidate in the whole text.
_MAX_LOOKUPS = 60

DEFAULTS = {"phrase": 4, "phrase_stopword": 3, "rare_term": 3}


def unique_to(corpus: GoldCorpus, book_id: int, text: str) -> bool:
    """The whole correctness argument, in one comparison.

    Empty would be the verifier's `literal not found`; more than one would be
    its `literal occurs in N books`, and an ambiguous literal measures luck
    rather than retrieval.
    """
    return corpus.books_containing(text) == {book_id}


def generate(book_id: int, corpus: GoldCorpus, fragments: list[Fragment],
             wanted: dict[str, int]) -> list[dict]:
    """The gold entries for one book, in file order: phrases then terms."""
    usable = candidates.usable(fragments)
    config = next((f.fts_config for f in usable), "simple")

    sentences = candidates.sentence_candidates(fragments)
    phrase_pool: list[str] = []
    stopword_pool: list[str] = []
    # Evaluate every spread sample rather than stopping once a quota fills:
    # `phrase` sentences (higher lexeme ratio) tend to qualify sooner than
    # `phrase_stopword` ones, so breaking early left `phrase` filled entirely
    # from whatever fraction of the book was scanned first. Both pools are
    # built from the full spread, then each is spread again below to pick the
    # final count — spreading twice is what actually spreads the output.
    for sentence in candidates.spread(sentences, _MAX_LOOKUPS):
        ratio = corpus.lexeme_count(sentence, config) / len(sentence.split())
        pool = stopword_pool if ratio <= STOPWORD_RATIO else phrase_pool
        if unique_to(corpus, book_id, sentence):
            pool.append(sentence)

    phrases = candidates.spread(phrase_pool, wanted.get("phrase", 0))
    stopword_phrases = candidates.spread(
        stopword_pool, wanted.get("phrase_stopword", 0))

    # `term_candidates` sorts by (count, term): rarity first, alphabetically
    # within a tie. Hundreds of terms in a real book share count == 1, so a
    # plain prefix walk that breaks at quota only ever reaches the
    # alphabetically-first hapaxes — the same clustering the phrase/stopword
    # pools above avoid by spreading rather than consuming. The rarity-ordered
    # budget prefix stays (spreading the *whole* term list would trade rarity
    # for coverage), but which of those _MAX_LOOKUPS terms gets tried, and
    # which of the survivors is kept, are both spread instead of walked.
    term_pool: list[str] = []
    for term in candidates.spread(
            candidates.term_candidates(fragments)[:_MAX_LOOKUPS], _MAX_LOOKUPS):
        if unique_to(corpus, book_id, term):
            term_pool.append(term)
    terms = candidates.spread(term_pool, wanted.get("rare_term", 0))

    return (
        [gold_entries.entry("phrase", text, book_id) for text in phrases]
        + [gold_entries.entry("phrase_stopword", text, book_id)
           for text in stopword_phrases]
        + [gold_entries.entry("rare_term", text, book_id) for text in terms]
    )


@dataclass
class GenerateGrowthGold:
    """Literal gold for one growth book, written to the growth gold directory.

    Idempotent: a second run over the same book adds nothing and writes
    nothing. A book with hand-written gold is never touched.
    """

    corpus: GoldCorpus
    fragments: Callable[[int], list[Fragment]]
    metadata: Callable[[int], tuple[str, str] | None]
    files: GoldFileStore

    def __call__(self, book_id: int) -> dict:
        if self.files.hand_written(book_id):
            return {"book_id": book_id, "skipped": "hand-written gold exists"}
        book_fragments = self.fragments(book_id)
        if not book_fragments:
            return {"book_id": book_id, "skipped": "no fragments"}
        entries = generate(book_id, self.corpus, book_fragments, DEFAULTS)
        existing = self.files.read(book_id)
        if existing is None:
            title, language = self.metadata(book_id) or ("", "en")
            existing = {**gold_entries.empty(book_id, title, language),
                        "source": "generated"}
        merged, added = gold_entries.merge(existing, entries)
        path = self.files.write(book_id, merged) if added else None
        return {"book_id": book_id, "added": len(added), "path": path}
