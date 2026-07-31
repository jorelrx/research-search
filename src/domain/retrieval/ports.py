"""What the outside world must provide for search to answer a question."""
from __future__ import annotations

from typing import Protocol

from .passage import HydratedFragment


class PassageHydrator(Protocol):
    """Fetches text and provenance for fused result keys, in one round-trip."""

    def hydrate(self, keys: list[str]) -> dict[str, HydratedFragment]: ...


class Reranker(Protocol):
    """Scores question/passage pairs by reading both together.

    A cross-encoder, unlike the bi-encoder behind `dense`, sees the question
    and the text in the same forward pass — far more accurate, and impossible
    to index, so it only ever runs over a shortlist.
    """

    def score(self, question: str, texts: list[str]) -> list[float]: ...


class UnansweredLog(Protocol):
    """The one thing `search` is allowed to write: an unanswered question."""

    def register(self, question: str) -> None: ...
