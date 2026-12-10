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
    tune_min_net_wins: int = Field(description="Net wins a retuned search needs to be accepted.")
    tune_judge_calls: int = Field(description="Judge calls a tuning run may spend.")
    writer_provider: str = Field(description="Empty inherits RESEARCH_LLM_PROVIDER.")
    writer_model: str
    mind_max_minutes: int = Field(
        description="Minutes a growth_mind run may spend; checked between books "
                    "(one large book can overrun). 0 = no limit.")
    analysis_llm_calls: int = Field(
        description="Judge calls the daily gap analysis may spend. With 0, or once "
                    "spent, the run stops at the first gap that needs the judge.")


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
    tune_min_net_wins: int | None = None
    tune_judge_calls: int | None = None
    writer_provider: str | None = None
    writer_model: str | None = None
    mind_max_minutes: int | None = Field(
        default=None, description="Minutes a growth_mind run may spend; checked between "
                                  "books (one large book can overrun). 0 = no limit.")
    analysis_llm_calls: int | None = Field(
        default=None, description="Judge calls the daily gap analysis may spend. With 0, "
                                  "or once spent, the run stops at the first gap that "
                                  "needs the judge.")


class GapOut(BaseModel):
    id: int
    state: str
    label: str
    size: int
    created_at: datetime
    updated_at: datetime
    origin: str
    diagnosis: str | None = None
    book_attempts: int = 0
    tune_attempts: int = 0


class GapListOut(BaseModel):
    gaps: list[GapOut]


class GapQuestionOut(BaseModel):
    search_id: int
    question: str
    origin: str
    ts: datetime
    feedback: str | None = None
    judgement: str | None = None


class GapAttemptOut(BaseModel):
    id: int
    book_id: int | None = None
    origin: str
    state: str
    reason: str | None = None
    outcome: str | None = None
    served: int | None = None
    total: int | None = None
    error: str | None = None
    created_at: datetime


class GrowthEventOut(BaseModel):
    id: int
    ts: datetime
    kind: str
    gap_id: int | None = None
    book_id: int | None = None
    data: dict = Field(default_factory=dict)


class GapDetailOut(GapOut):
    questions: list[GapQuestionOut]
    evidence: dict = Field(default_factory=dict)
    attempts: list[GapAttemptOut] = Field(default_factory=list)
    events: list[GrowthEventOut] = Field(
        default_factory=list, description="The gap's diary, across cycles.")


class GrowthRequestIn(BaseModel):
    description: str = Field(min_length=3, max_length=2000,
                             description="The book or subject the user wants in the acervo.")
    run_now: bool = Field(False, description="Also enqueue a growth cycle right away.")


class GrowthRequestOut(BaseModel):
    gap_id: int
    job_id: str | None = None


class GrowthRunBookOut(BaseModel):
    book_id: int
    origin: str
    gap_id: int | None = None
    attempt_id: int | None = None
    attempt_state: str | None = None
    mind_phase: str | None = None


class GrowthRunOut(BaseModel):
    job_id: str
    state: str
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    cycle: int | None = None
    note: str | None = None
    budget: dict | None = None
    event_count: int
    error: str = ""


class GrowthRunListOut(BaseModel):
    runs: list[GrowthRunOut]


class GrowthRunDetailOut(GrowthRunOut):
    result: dict | None = None
    events: list[GrowthEventOut]
    llm_calls: dict[str, int]
    books: list[GrowthRunBookOut]


class AnalysisPathOut(BaseModel):
    rank: int | None = Field(
        None, description="1-based position of the first relevant passage in the path's "
                          "top 8; null when none (see `unknown`).")
    unknown: bool = Field(False, description="No relevant passage found, but some "
                                             "passage of the top is still unjudged.")
    unavailable: bool = Field(False, description="The path could not be measured.")
    deep_rank: int | None = None
    empty: bool = False
    took_ms: int = 0
    top: list[list] = Field(default_factory=list, description="`[book_id, path]` pairs.")
    causes: list[str] = Field(default_factory=list)


class AnalysisQuestionOut(BaseModel):
    question: str
    question_norm: str
    paths: dict[str, AnalysisPathOut]


class GapAnalysisOut(BaseModel):
    id: int
    job_id: str
    stage: str = Field(description="baseline, after_ingest or after_mind.")
    created_at: datetime
    config_version: int | None = None
    books: list = Field(default_factory=list, description="`[book_id, mind_phase]` pairs.")
    summary: dict = Field(default_factory=dict)
    questions: list[AnalysisQuestionOut]


class GapAnalysisListOut(BaseModel):
    gap_id: int
    latest: dict[str, GapAnalysisOut] = Field(
        description="The newest analysis of each stage.")
    history: list[GapAnalysisOut] = Field(description="Newest first, up to `limit`.")


class AnalysisLastRunOut(BaseModel):
    job_id: str
    state: str
    summary: dict | None = Field(None, description="The run's own summary, once it ended.")


class AnalysisOverviewOut(BaseModel):
    last_run: AnalysisLastRunOut | None = None
    summary: dict = Field(description="Over the newest analysis of each gap that is not "
                                      "closed now.")
    closed_gap_ids: list[int] = Field(
        description="Analysed gaps that are closed, left out of `summary`.")
