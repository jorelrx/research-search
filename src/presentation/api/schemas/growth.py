"""The growth loop from outside: its settings and the gaps it found."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class GrowthSettingsOut(BaseModel):
    enabled: bool
    daily_at: str = Field(description="Local time (HH:MM) after which the day's cycle runs.")
    judge_sample: int
    gap_merge_score: float
    max_llm_calls: int
    judge_provider: str = Field(description="Empty inherits RESEARCH_LLM_PROVIDER.")
    judge_model: str = Field(description="Empty inherits the provider's model.")
    daily_limit: int = Field(description="Books the cycle may bring in per day.")
    max_book_attempts: int
    invent_every: int = Field(description="Run the question inventor every N cycles.")
    invent_count: int
    diagnose_questions: int
    librarian_provider: str = Field(description="Empty inherits RESEARCH_LLM_PROVIDER.")
    librarian_model: str
    inventor_provider: str = Field(description="Empty inherits RESEARCH_LLM_PROVIDER.")
    inventor_model: str


class GrowthSettingsIn(BaseModel):
    """Every field optional: what is left out keeps its current value."""

    enabled: bool | None = None
    daily_at: str | None = None
    judge_sample: int | None = None
    gap_merge_score: float | None = None
    max_llm_calls: int | None = None
    judge_provider: str | None = None
    judge_model: str | None = None
    daily_limit: int | None = None
    max_book_attempts: int | None = None
    invent_every: int | None = None
    invent_count: int | None = None
    diagnose_questions: int | None = None
    librarian_provider: str | None = None
    librarian_model: str | None = None
    inventor_provider: str | None = None
    inventor_model: str | None = None


class GapOut(BaseModel):
    id: int
    state: str
    label: str
    size: int
    created_at: datetime
    updated_at: datetime


class GapListOut(BaseModel):
    gaps: list[GapOut]


class GapQuestionOut(BaseModel):
    search_id: int
    question: str
    origin: str
    ts: datetime
    feedback: str | None = None
    judgement: str | None = None


class GapDetailOut(GapOut):
    questions: list[GapQuestionOut]
