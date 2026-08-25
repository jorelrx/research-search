"""A unit of long work. Stdlib only, like every other domain module."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


class JobState:
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    TERMINAL = (COMPLETED, FAILED, CANCELLED)


class JobKind:
    INGEST = "ingest"
    REINDEX = "reindex"
    BACKFILL = "backfill"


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
        return self.state in JobState.TERMINAL
