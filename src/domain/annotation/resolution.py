"""Concept resolution: the same notion reached from several books.

Annotation resolves a concept only by its normalised label, so "Duration" and
"Real duration" from the same author stay two concepts. Resolution compares
labels (a store and a vector index do that) and records what it decided; this
module holds the shapes and the one rule about which concept survives.
"""
from __future__ import annotations

from dataclasses import dataclass

from domain.annotation.anchor import concept_key

#: What the judge may say about two labels. `broader`/`narrower` are read
#: from the first concept's point of view: "a is broader than b".
CONCEPT_VERDICTS = ("same", "broader", "narrower", "related", "distinct")

#: How a merge was decided: a vector score high enough on its own, or the judge.
MERGE_METHODS = ("vector", "judge")

#: The links a judge can leave between two concepts that stay apart.
LINK_KINDS = ("broader", "related")


def reoriented(verdict: str, swapped: bool) -> str:
    """The verdict read from the other side of the pair: `broader` and
    `narrower` trade places, the symmetric verdicts stay."""
    if not swapped:
        return verdict
    return {"broader": "narrower", "narrower": "broader"}.get(verdict, verdict)


@dataclass(frozen=True)
class ConceptLabel:
    id: int
    key: str
    label_en: str
    label_pt: str
    books: int
    fragments: int
    #: Up to two quotes from `fragment_concept`, so a judge sees the usage.
    quotes: tuple[str, ...]


@dataclass(frozen=True)
class ConceptPair:
    a: ConceptLabel
    b: ConceptLabel
    score: float


@dataclass(frozen=True)
class ConceptVerdict:
    a_id: int
    b_id: int
    verdict: str


def canonical(a: ConceptLabel, b: ConceptLabel) -> tuple[ConceptLabel, ConceptLabel]:
    """`(kept, merged away)`: the concept seen in more books, then in more
    fragments, then the older one (lower id). Deterministic, so two runs over
    the same labels merge the same way."""
    first, second = sorted((a, b), key=lambda c: (-c.books, -c.fragments, c.id))
    return first, second


def same_label_pt_pairs(labels: list[ConceptLabel]) -> list[tuple[int, int]]:
    """(smaller id, larger id) of every two concepts whose Portuguese labels
    have the same non-empty `concept_key` ("vontade": Will and Volition),
    sorted. Resolution judges these even below the vector band: two labels
    the annotator translated the same are worth one question."""
    groups: dict[str, list[int]] = {}
    for label in labels:
        key = concept_key(label.label_pt or "")
        if key:
            groups.setdefault(key, []).append(label.id)
    pairs = set()
    for ids in groups.values():
        ids = sorted(ids)
        for i, a in enumerate(ids):
            for b in ids[i + 1:]:
                pairs.add((a, b))
    return sorted(pairs)
