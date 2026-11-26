"""Rules of `/concepts/search`: how a literal match and a label vector compare.

Three layers find a concept: its label (English or Portuguese, or a label
merged into it), one of its aliases, and the dense vector of its label. The
literal layers score by fixed constants; the vector layer by its cosine. A
concept found by several layers keeps its best hit.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

MATCHES = ("label", "alias", "vector")
EXACT_LABEL, EXACT_ALIAS, PREFIX_LABEL, PREFIX_ALIAS = 1.0, 0.9, 0.5, 0.4

_PREFERENCE = {match: i for i, match in enumerate(MATCHES)}


class EmptyConceptQuery(ValueError):
    """The query has no letter or digit to search for."""


@dataclass(frozen=True)
class ConceptHit:
    concept_id: int
    match: str
    score: float


def best_per_concept(hits: Iterable[ConceptHit]) -> dict[int, ConceptHit]:
    """One hit per concept: the highest score; on a tie label > alias > vector."""
    best: dict[int, ConceptHit] = {}
    for hit in hits:
        current = best.get(hit.concept_id)
        if current is None or (hit.score, -_PREFERENCE[hit.match]) > (
                current.score, -_PREFERENCE[current.match]):
            best[hit.concept_id] = hit
    return best


def ordered(best: dict[int, ConceptHit],
            stats: dict[int, tuple[int, int]]) -> list[ConceptHit]:
    """By score, then books, then claims (`stats[id] = (books, claims)`), then id."""
    def key(hit: ConceptHit):
        books, claims = stats.get(hit.concept_id, (0, 0))
        return (-hit.score, -books, -claims, hit.concept_id)
    return sorted(best.values(), key=key)
