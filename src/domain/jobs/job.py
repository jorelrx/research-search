"""A unit of long work. Stdlib only, like every other domain module."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    # Stopped because the LLM provider's quota is spent: resumable later.
    QUOTA_EXHAUSTED = "quota_exhausted"


class JobKind(StrEnum):
    INGEST = "ingest"
    REINDEX = "reindex"
    BACKFILL = "backfill"
    LINK = "link"
    GRAPH_REBUILD = "graph_rebuild"
    ANNOTATE = "annotate"
    ANNOTATE_BACKFILL = "annotate_backfill"
    RESOLVE_CONCEPTS = "resolve_concepts"
    RELATE = "relate"
    RELATE_BACKFILL = "relate_backfill"
    PROJECT_MIND = "project_mind"
    GROWTH_CYCLE = "growth_cycle"
    GROWTH_FOLLOWUP = "growth_followup"
    GROWTH_MIND = "growth_mind"
    TUNE_SEARCH = "tune_search"
    INHERIT_BOOKS = "inherit_books"
    GAP_ANALYSIS = "gap_analysis"


TERMINAL_STATES = (JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED,
                   JobState.QUOTA_EXHAUSTED)
# What `POST /jobs/{id}/resume` puts back in the queue.
RESUMABLE_STATES = (JobState.FAILED, JobState.CANCELLED, JobState.QUOTA_EXHAUSTED)


@dataclass
class Job:
    id: str
    kind: str
    state: str
    book_id: int | None = None
    params: dict = field(default_factory=dict)
    stages: list[str] = field(default_factory=list)
    stage: str = ""
    stage_index: int | None = None
    done: int = 0
    total: int | None = None
    detail: str = ""
    notes: list[str] = field(default_factory=list)
    result: dict | None = None
    error: str = ""
    cancel_requested: bool = False
    created_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None

    def finished(self) -> bool:
        return self.state in TERMINAL_STATES
