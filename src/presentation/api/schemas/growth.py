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


class GrowthSettingsIn(BaseModel):
    """Every field optional: what is left out keeps its current value."""

    enabled: bool | None = None
    daily_at: str | None = None
    judge_sample: int | None = None
    gap_merge_score: float | None = None
    max_llm_calls: int | None = None
    judge_provider: str | None = None
    judge_model: str | None = None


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
