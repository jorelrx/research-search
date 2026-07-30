"""The default `ProgressReporter`: reports nothing."""
from __future__ import annotations


class NullProgress:
    """No-op implementation, so a use case never has to check for None and
    callers outside the CLI (tests, scripts) can ignore progress entirely."""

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
