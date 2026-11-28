"""What the outside world must provide for search to answer a question."""
from __future__ import annotations

from typing import Protocol

from .passage import HydratedFragment
from .search_config import SearchConfig, SearchParams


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


class SearchConfigStore(Protocol):
    """The versioned search configurations; exactly one is active."""

    def active(self) -> SearchConfig | None: ...
    def ensure_initial(self, params: SearchParams) -> SearchConfig:
        """Writes version 1 (origin `env`, active) only into an empty table;
        returns the active configuration."""
        ...
    def add(self, params: SearchParams, origin: str, active: bool,
            measures: dict, expected_active: int | None = None) -> SearchConfig:
        """With `expected_active`, an `active` row is activated only while that
        version is still the active one, checked under the write lock;
        otherwise it is stored inactive with `superseded(measures)`."""
        ...
    def activate(self, version: int) -> SearchConfig | None: ...
    def get(self, version: int) -> SearchConfig | None: ...
    def list(self, limit: int) -> list[SearchConfig]:
        """Newest first."""
        ...


class SearchConfigSource(Protocol):
    def current(self) -> tuple[SearchParams, int | None]: ...


class UnansweredLog(Protocol):
    """The one thing `search` is allowed to write: an unanswered question."""

    def register(self, question: str) -> None: ...
