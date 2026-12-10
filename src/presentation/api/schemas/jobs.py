"""What a job looks like from outside."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class JobOut(BaseModel):
    id: str
    kind: str
    state: str
    book_id: int | None = None
    params: dict = Field(
        default={}, description="What the job was launched with (`force`, "
                                "`reingest`, `paths`, `attempt_id`…).")
    stages: list[str] = Field(
        default=[], description="Every stage this run will go through, "
                                "announced before the first one opens.")
    stage: str = ""
    stage_index: int | None = None
    done: int = 0
    total: int | None = None
    detail: str = ""
    notes: list[str] = []
    result: dict | None = None
    error: str = ""
    cancel_requested: bool = False
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class JobListOut(BaseModel):
    jobs: list[JobOut]


class JobAccepted(BaseModel):
    job_id: str
    state: str
    events: str = Field(description="SSE URL for live progress.")
