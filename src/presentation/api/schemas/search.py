"""What a search answers with.

Designed to fit in an agent's context: `strategies` and `neighbours` are None
unless asked for, because each roughly doubles the payload and a reader who
only wants the quotation pays for neither.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from presentation.api.schemas.concepts import ClaimOut


class PassageOut(BaseModel):
    path: str = Field(description="Canonical path — cite this, it is stable "
                                  "across re-fragmentation of other books.")
    book_id: int
    book_title: str
    authors: list[str]
    breadcrumb: str
    text: str
    voice: str = Field(description="Who speaks in this passage: author, editor, "
                                   "translator... Set per division, not per sentence, "
                                   "so a quotation inside an author's passage is still "
                                   "'author'.")
    role: str = Field(description="Semantic role of the division the passage belongs "
                                   "to (content, preface, appendix, notes...).")
    language: str = Field(description="Language code of the passage text.")
    url: str
    score: float
    rerank_score: float | None = None
    strategies: dict[str, float] | None = Field(
        default=None, description="Per-strategy scores. Only with explain=true.")
    neighbours: list[str] | None = Field(
        default=None, description="Surrounding passages. Only with neighbours=true.")
    notes: list[dict[str, str]] | None = Field(
        default=None, description="Cited source footnotes. Only with notes=true.")
    claims: list[ClaimOut] | None = Field(
        default=None, description="The claims anchored in this passage. Only with "
                                  "claims=true: [] when the passage was not annotated; "
                                  "null when not asked for, or when reading them failed "
                                  "(then `warnings` says so).")


class SearchOut(BaseModel):
    question: str
    took_ms: int = Field(description="Time of the search itself (strategies, fusion, "
                                     "hydration, rerank). Reading the claims "
                                     "(claims=true) is not included: measure it on "
                                     "the client's clock.")
    candidates: int
    warnings: list[str] = []
    passages: list[PassageOut] = []
    search_id: int | None = Field(
        default=None, description="Id of the logged search, for "
                                  "`POST /search/{search_id}/feedback`. Null when "
                                  "the search could not be logged.")


class PassageRef(BaseModel):
    """A passage of the search, by book and path: a path alone repeats across books."""

    book_id: int
    path: str


class FeedbackIn(BaseModel):
    verdict: Literal["useless", "partial", "useful"]
    reason: str = Field(default="", max_length=2000)
    passages: list[PassageRef] = Field(
        default=[], max_length=50,
        description="The passages the verdict is about (optional).")


class FeedbackOut(BaseModel):
    search_id: int
    verdict: str
