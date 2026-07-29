"""What the outside world must provide for search to answer a question."""
from __future__ import annotations

from typing import Protocol

from .passage import HydratedFragment


class PassageHydrator(Protocol):
    """Fetches text and provenance for fused result keys, in one round-trip."""

    def hydrate(self, keys: list[str]) -> dict[str, HydratedFragment]: ...


class UnansweredLog(Protocol):
    """The one thing `search` is allowed to write: an unanswered question."""

    def register(self, question: str) -> None: ...
