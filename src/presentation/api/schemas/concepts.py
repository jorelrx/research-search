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


class ConceptSearchOut(BaseModel):
    concepts: list[ConceptOut]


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
