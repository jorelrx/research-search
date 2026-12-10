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


class ClaimIndex(Protocol):
    """One dense point per claim (`claim.text_pt`), keyed by the claim id —
    the `claim` path through the mind (spec 6.3, B2)."""

    def nearest(self, dense: list[float], limit: int,
                book_ids: list[int] | None) -> list[tuple[int, str, float]]:
        """`(book_id, path, cosine)` of the `limit` closest claims, best first,
        restricted to `book_ids` when given. Raises when the index is missing."""
        ...
    def ids(self) -> set[int]: ...
    def upsert(self, points: list[tuple[int, int, str, list[float]]]) -> None:
        """`(claim_id, book_id, path, dense)` per point."""
        ...
    def delete(self, ids: list[int]) -> None: ...
    def ensure(self) -> None:
        """Creates the index when missing."""
        ...


class ClaimSource(Protocol):
    """The claims the mind holds, read for the claim index."""

    def claims_by_ids(self, ids: list[int]) -> list[tuple[int, int, str, str]]:
        """`(claim_id, book_id, path, text_pt)` of those ids that exist, by id."""
        ...
    def ids(self) -> set[int]: ...


class UnansweredLog(Protocol):
    """The one thing `search` is allowed to write: an unanswered question."""

    def register(self, question: str) -> None: ...
