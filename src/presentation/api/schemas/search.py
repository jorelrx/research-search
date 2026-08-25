"""What a search answers with.

Designed to fit in an agent's context: `strategies` and `neighbours` are None
unless asked for, because each roughly doubles the payload and a reader who
only wants the quotation pays for neither.
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class PassageOut(BaseModel):
    path: str = Field(description="Canonical path — cite this, it is stable "
                                  "across re-fragmentation of other books.")
    book_id: int
    book_title: str
    authors: list[str]
    breadcrumb: str
    text: str
    url: str
    score: float
    rerank_score: float | None = None
    strategies: dict[str, float] | None = Field(
        default=None, description="Per-strategy scores. Only with explain=true.")
    neighbours: list[str] | None = Field(
        default=None, description="Surrounding passages. Only with neighbours=true.")


class SearchOut(BaseModel):
    question: str
    took_ms: int
    candidates: int
    warnings: list[str] = []
    passages: list[PassageOut] = []
