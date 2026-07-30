"""Progress reporting, a cross-cutting contract.

Every layer may report progress — a use case advancing over fragments,
`infrastructure/provisioning` waiting for a container to come up — and none of
them may know how it is drawn. Only `presentation` renders it (see
presentation.progress.rich_reporter).

Lifecycle rule: whoever knows a stage's *name and numbering* opens and closes
it (`begin_stage`/`end_stage`); whatever runs inside that stage only reports
its own count (`set_total`/`advance`). That keeps `2/6` from being spelled in
two places, and keeps use cases callable outside the CLI.
"""
from __future__ import annotations

from typing import Protocol


class ProgressReporter(Protocol):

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


class NullProgress:
    """The default everywhere: reports nothing, so no caller has to check for
    None and nothing outside the CLI has to care."""

    def begin_stage(self, label: str, total: int | None = None) -> None:
        return None

    def set_total(self, total: int) -> None:
        return None

    def advance(self, amount: int = 1) -> None:
        return None

    def end_stage(self, summary: str = "") -> None:
        return None

    def note(self, text: str) -> None:
        return None
