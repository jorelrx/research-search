"""What the concept routes return."""
from __future__ import annotations

from pydantic import BaseModel


class ConceptOut(BaseModel):
    id: int
    label_en: str
    label_pt: str = ""
    aliases: list[str] = []
    books: int = 0
    claims: int = 0


class ConceptMatchOut(ConceptOut):
    match: str
    """Which layer found it: `label` (English or Portuguese label, or a label
    merged into it), `alias`, or `vector` (the label's dense vector)."""
    score: float
    """1.0 exact label, 0.9 exact alias, 0.5 label prefix, 0.4 alias prefix;
    for `vector`, the cosine of the label vector to the query."""


class ConceptSearchOut(BaseModel):
    concepts: list[ConceptMatchOut]
    warnings: list[str] = []
    """Non-empty when a layer failed (the vector search, say) and the answer
    comes from the others."""


class ClaimConceptOut(BaseModel):
    id: int
    label_en: str
    label_pt: str = ""


class ClaimOut(BaseModel):
    """A claim the annotation anchored in the passage (Fase 2): who holds it
    (`speaker`, `speaker_name` as recorded), what the passage does with it
    (`stance`), the literal `quote` it rests on, and the concepts it is about."""
    id: int
    speaker: str
    speaker_name: str = ""
    stance: str
    quote: str
    text_pt: str
    concepts: list[ClaimConceptOut] = []


class PositionClaimOut(BaseModel):
    id: int
    path: str
    text_pt: str
    stance: str
    speaker: str
    speaker_name: str = ""
    quote: str


class PositionOut(BaseModel):
    author: str
    """Who holds these claims: the book's authors, or the quoted, editor or
    translator speaker by name (the `SPOKEN_BY` rule)."""
    book_id: int
    title: str
    claims: list[PositionClaimOut]


class PositionsOut(BaseModel):
    concept: ConceptOut
    positions: list[PositionOut]


class DebateSideOut(PositionClaimOut):
    book_id: int
    title: str
    author: str


class DebateRelationOut(BaseModel):
    relation: str
    a: DebateSideOut
    b: DebateSideOut
    quote_a: str
    quote_b: str
    note_pt: str = ""
    echo_score: float


class DebateOut(BaseModel):
    concept: ConceptOut
    relations: list[DebateRelationOut]
