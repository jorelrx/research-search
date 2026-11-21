"""Progress reporting, a cross-cutting contract.

Every layer may report progress — a use case advancing over fragments,
`infrastructure/provisioning` waiting for a container to come up — and none of
them may know how it is drawn. Only `presentation` renders it (see
presentation.progress.rich_reporter).

Lifecycle rule: whoever knows a stage's *name and numbering* opens and closes
it (`begin_stage`/`end_stage`); whatever runs inside that stage only reports
its own count (`set_total`/`advance`). That keeps `2/7` from being spelled in
two places, and keeps use cases callable outside the CLI.
"""
from __future__ import annotations

from contextlib import nullcontext
from typing import ContextManager, Protocol


class ProgressReporter(Protocol):

    def paused(self) -> ContextManager[None]:
        """Stop drawing while the caller owns the terminal — an `input()`
        prompt, or a block of results printed to stdout. A renderer that draws
        nothing returns a no-op."""

    def plan(self, labels: list[str]) -> None:
        """Announce every stage this run will go through, in order, before the
        first one opens. Lets a renderer show what is still coming instead of
        one stage at a time. Optional: a caller that cannot know its stages
        upfront simply never calls it."""

    def begin_stage(self, label: str, total: int | None = None) -> None:
        """Open a stage. `total` unknown at this point means an indeterminate
        stage until someone calls `set_total`."""

    def set_total(self, total: int) -> None:
        """Declare how many items the open stage has, once it is known."""

    def advance(self, amount: int = 1) -> None:
        """One more item of the open stage is done."""

    def detail(self, text: str) -> None:
        """What the open stage is doing *right now* — which fragment, which
        batch, which HTTP call. Transient: each call replaces the last, and
        closing the stage clears it. Use `note` for something that must stay
        on screen."""

    def end_stage(self, summary: str = "") -> None:
        """Close the open stage. Safe to call when no stage is open."""

    def note(self, text: str) -> None:
        """A line worth showing that is not stage progress — a title, a
        coverage figure, a parser warning."""


class NullProgress:
    """The default everywhere: reports nothing, so no caller has to check for
    None and nothing outside the CLI has to care."""

    def paused(self) -> ContextManager[None]:
        return nullcontext()

    def plan(self, labels: list[str]) -> None:
        return None

    def begin_stage(self, label: str, total: int | None = None) -> None:
        return None

    def set_total(self, total: int) -> None:
        return None

    def advance(self, amount: int = 1) -> None:
        return None

    def detail(self, text: str) -> None:
        return None

    def end_stage(self, summary: str = "") -> None:
        return None

    def note(self, text: str) -> None:
        return None
