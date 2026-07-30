"""Ports the ingestion use cases depend on."""
from __future__ import annotations

from typing import Protocol


class ProgressReporter(Protocol):
    """Reports how far a long stage has got. Implemented in `presentation`
    (see presentation.progress.rich_reporter) — the use cases never know
    whether anything is being drawn.

    Stage lifecycle belongs to whoever knows the stage numbering: `IngestBook`
    calls `begin_stage`/`end_stage`, and the use cases it drives only call
    `set_total`/`advance` inside the stage already opened for them.
    """

    def begin_stage(self, label: str, total: int | None = None) -> None:
        """Open a stage. `total` unknown at this point means an indeterminate
        stage until someone calls `set_total`."""

    def set_total(self, total: int) -> None:
        """Declare how many items the open stage has, once it is known."""

    def advance(self, amount: int = 1) -> None:
        """One more item of the open stage is done."""

    def end_stage(self, summary: str = "") -> None:
        """Close the open stage. Safe to call when no stage is open."""

    def note(self, text: str) -> None:
        """A line worth showing that is not stage progress — a title, a
        coverage figure, a parser warning."""
