"""The two retrieval paths through the mind (spec 6.3, B1 and B2).

Both implement `domain.retrieval.strategy.RetrievalStrategy` and call no
generative model (D1). They are built by name beside the others but stay out
of `KNOWN_STRATEGIES`: no `search_config` can name them yet, only the
evaluation harness measures them.

- `concept` (B1): the concepts the question names (`SearchConcepts`, three at
  most), then every claim of each (`ConceptReader.positions`). A fragment
  scores the sum, over the concepts found, of the concept's score times that
  concept's claims in the fragment.
- `claim` (B2): the 64 claims whose `text_pt` vector is closest to the
  question's dense vector; a fragment scores the best cosine of its claims.

Ties break by reading order: book id, then the path in natural order.

Only the book filter is honoured, and it reaches the store: `positions`
filters by book before its 500-claim limit, `nearest` before its 64. A claim
carries neither the language, role, voice nor authors of its fragment, so
those filters are ignored here: under one of them, these paths can bring a
passage the filter would exclude.

`concept` reuses the dense vector `Query` already carries (no second
encoding). A warning from the concept search (its vector layer down) with no
concept found is raised, so `SearchAcervo` records it as this strategy's
warning; with concepts found, the lexical answer stands and the warning is
logged.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable

from domain.annotation.concept_search import EmptyConceptQuery
from domain.retrieval.filters import Filters
from domain.retrieval.ports import ClaimIndex
from domain.retrieval.query import Query
from domain.retrieval.result import Result

log = logging.getLogger(__name__)

CONCEPTS_PER_QUESTION = 3
POSITIONS_LIMIT = 500
NEAREST_CLAIMS = 64

_DIGITS = re.compile(r"(\d+)")


def reading_key(path: str) -> tuple:
    """A path in reading order: "2.2.p9" before "2.2.p10" before "2.10.p1".

    `re.split` with a capturing group alternates text and digits, so the
    parts compare position by position as str with str and int with int."""
    parts = _DIGITS.split(path)
    return tuple(int(part) if i % 2 else part for i, part in enumerate(parts))


def _ranked(scores: dict[tuple[int, str], float], name: str, limit: int) -> list[Result]:
    ordered = sorted(scores.items(),
                     key=lambda item: (-item[1], item[0][0], reading_key(item[0][1])))
    return [Result(book_id=book_id, path=path, score=score, strategy=name)
            for (book_id, path), score in ordered[:limit]]


class ConceptStrategy:
    """Implements domain.retrieval.strategy.RetrievalStrategy."""

    name = "concept"

    def __init__(self, find_concepts: Callable[..., tuple[list[dict], list[str]]],
                 positions: Callable[..., list[dict]]) -> None:
        """`find_concepts(q, limit, dense=None)` is a `SearchConcepts`;
        `positions(concept_id, limit, book_ids=None)` is
        `ConceptReader.positions`."""
        self.find_concepts = find_concepts
        self.positions = positions

    def execute(self, query: Query, filters: Filters, limit: int) -> list[Result]:
        try:
            if query.dense:
                concepts, warnings = self.find_concepts(
                    query.text, CONCEPTS_PER_QUESTION, dense=list(query.dense))
            else:
                concepts, warnings = self.find_concepts(query.text, CONCEPTS_PER_QUESTION)
        except EmptyConceptQuery:
            return []
        if warnings:
            if not concepts:
                raise RuntimeError("; ".join(warnings))
            log.warning("concept strategy: %s", "; ".join(warnings))
        books = sorted(set(filters.books))
        scores: dict[tuple[int, str], float] = {}
        for concept in concepts:
            weight = float(concept["score"])
            groups = (self.positions(concept["id"], POSITIONS_LIMIT, book_ids=books)
                      if books else self.positions(concept["id"], POSITIONS_LIMIT))
            # One fragment's claims may sit in several groups (one per holder).
            for group in groups:
                if books and group["book_id"] not in books:
                    continue
                for claim in group["claims"]:
                    key = (group["book_id"], claim["path"])
                    scores[key] = scores.get(key, 0.0) + weight
        return _ranked(scores, self.name, limit)


class ClaimStrategy:
    """Implements domain.retrieval.strategy.RetrievalStrategy."""

    name = "claim"

    def __init__(self, index: ClaimIndex) -> None:
        self.index = index

    def execute(self, query: Query, filters: Filters, limit: int) -> list[Result]:
        if not query.dense:
            return []
        hits = self.index.nearest(list(query.dense), NEAREST_CLAIMS,
                                  list(filters.books) or None)
        scores: dict[tuple[int, str], float] = {}
        for book_id, path, score in hits:
            key = (book_id, path)
            if score > scores.get(key, float("-inf")):
                scores[key] = float(score)
        return _ranked(scores, self.name, limit)
