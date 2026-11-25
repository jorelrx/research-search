"""What a relation judge receives and returns. Stdlib only.

A pair is two echoing fragments of books with no author in common. Each side
carries the fragment text and the claims annotated on it that are positions
(`RELATABLE_STANCES`); the judge may relate a claim of one side to a claim of
the other, and the use case checks every answer by code before it is kept.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

RELATIONS = ("agrees", "opposes", "refines", "answers")
"""`agrees`/`opposes` are symmetric. `refines`/`answers` are oriented:
`claim_a REFINES claim_b` means a qualifies, narrows or extends b, and
`claim_a ANSWERS claim_b` means a replies to b."""

RELATABLE_STANCES = ("asserts", "rejects", "reports")
"""Only positions relate: an example, a hypothesis or a reductio step is
nobody's position."""


@dataclass(frozen=True)
class ClaimRef:
    id: int
    book_id: int
    path: str
    text_pt: str
    stance: str
    speaker: str
    speaker_name: str
    quote: str
    concept_ids: frozenset[int]
    concept_labels: tuple[tuple[int, str], ...] = ()
    """(concept id, English label) for every id in `concept_ids`, sorted by
    id: what the judge reads and what `shared_concepts` names."""


@dataclass(frozen=True)
class Side:
    book_id: int
    path: str
    text: str
    breadcrumb: str
    authors: tuple[str, ...]
    claims: tuple[ClaimRef, ...]

    @property
    def key(self) -> str:
        return f"{self.book_id}:{self.path}"

    def concept_ids(self) -> set[int]:
        return {cid for claim in self.claims for cid in claim.concept_ids}


@dataclass(frozen=True)
class PairInput:
    key: str
    a: Side
    b: Side
    echo_score: float
    shared_concepts: tuple[str, ...]


@dataclass(frozen=True)
class RelationDraft:
    pair_key: str
    claim_a: int
    claim_b: int
    relation: str
    quote_a: str
    quote_b: str
    note_pt: str


@dataclass(frozen=True)
class PairJudgement:
    """The judge's answer for one pair. An empty `relations` is an answer
    ("these do not relate"); a pair with no judgement was not answered."""
    pair_key: str
    relations: tuple[RelationDraft, ...]


def pair_key(a: Side, b: Side) -> str:
    """`a` must be the side of the lower book id (the orientation of
    `domain.thoughts.echo.aggregate`)."""
    return f"{a.key}|{b.key}"


def split_pair_key(key: str) -> tuple[int, str, int, str]:
    """`"11:1.p2|2680:3.p1"` -> `(11, "1.p2", 2680, "3.p1")`."""
    left, right = key.split("|", 1)
    book_a, path_a = left.split(":", 1)
    book_b, path_b = right.split(":", 1)
    return int(book_a), path_a, int(book_b), path_b


def claims_fingerprint(a: Side, b: Side) -> str:
    """sha256 of both sides' claims, sorted by id, each with its concept ids.

    A reannotation reinserts the claims of a fragment with new ids, and a
    concept merge can change which concepts two claims share (and so what
    the gate would accept): either way the fingerprint changes and the pair
    is judged again."""
    parts = sorted((c.id, tuple(sorted(c.concept_ids))) for c in (*a.claims, *b.claims))
    text = ";".join(f"{cid}:{','.join(map(str, concepts))}" for cid, concepts in parts)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def shared_concepts(a: Side, b: Side) -> tuple[str, ...]:
    """English labels of the concepts some claim of `a` and some claim of `b`
    both carry, sorted."""
    common = a.concept_ids() & b.concept_ids()
    labels = {cid: label for claim in (*a.claims, *b.claims)
              for cid, label in claim.concept_labels}
    return tuple(sorted(labels.get(cid, str(cid)) for cid in common))
