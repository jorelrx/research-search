"""What the relation routes accept and return."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class RelateIn(BaseModel):
    force: bool = False
    """Judge every candidate pair again, even those already judged with the
    same claims under the current prompt version."""


class RelationRunOut(BaseModel):
    id: int
    provider: str
    model: str
    prompt_version: str
    status: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    pairs_total: int = 0
    pairs_done: int = 0
    pairs_failed: int = 0
    relations_kept: int = 0
    relations_rejected: int = 0
    error: str | None = None


class RelationSideOut(BaseModel):
    book_id: int
    path: str
    text_pt: str
    quote: str


class RelationOut(BaseModel):
    relation: str
    echo_score: float
    note_pt: str = ""
    a: RelationSideOut
    b: RelationSideOut


class RelationsOut(BaseModel):
    book_id: int
    runs: list[RelationRunOut]
    relations: list[RelationOut]
