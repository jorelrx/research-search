"""Request and response bodies of the improvement routes."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class ImprovementOut(BaseModel):
    id: int
    gap_id: int | None
    book_id: int | None
    kind: str
    title: str
    evidence: dict
    diagnosis: str
    suggestion: str
    status: str
    note: str
    drafted: bool
    prompt_version: str
    provider: str
    model: str
    created_at: datetime | None
    updated_at: datetime | None
    file: str = Field(description="The markdown mirror's file name, without its directory.")


class ImprovementListOut(BaseModel):
    improvements: list[ImprovementOut]


class ImprovementDecisionIn(BaseModel):
    status: str | None = None
    note: str | None = None
