"""Ingestion pipeline stages."""
from __future__ import annotations

from enum import StrEnum


class IngestionStage(StrEnum):
    TEXT = "text"
    VECTORS = "vectors"
    COMPLETED = "completed"


class IngestionStatus(StrEnum):
    OK = "ok"
    ERROR = "error"


# Module-level aliases: the pipeline imports this module as `stage` and writes
# `stage.TEXT`, which must keep working.
TEXT = IngestionStage.TEXT
VECTORS = IngestionStage.VECTORS
COMPLETED = IngestionStage.COMPLETED
OK = IngestionStatus.OK
ERROR = IngestionStatus.ERROR
