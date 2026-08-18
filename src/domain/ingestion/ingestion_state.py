"""What the stores remember about a book's last ingestion.

`ingestion` has recorded stage, chunker and model since the schema was
written; until now nothing read it back to decide whether there was any work
left to do.
"""
from __future__ import annotations

from dataclasses import dataclass

from .ingestion_stage import COMPLETED, OK


@dataclass(frozen=True)
class IngestionState:
    book_id: int
    stage: str
    status: str
    chunker_version: str
    model_version: str

    def versions_match(self, chunker_version: str, model_version: str) -> bool:
        """Whether what is stored can be resumed at all.

        A different chunker moves every fragment path, and a different model
        puts the stored vectors in another space. Either way what is on disk
        cannot be extended — only replaced.
        """
        return (self.chunker_version == chunker_version
                and self.model_version == model_version)

    def completed_with(self, chunker_version: str, model_version: str) -> bool:
        """Whether there is nothing left to do for these versions."""
        return (self.stage == COMPLETED and self.status == OK
                and self.versions_match(chunker_version, model_version))
