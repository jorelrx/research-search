"""One transaction spanning several repositories.

Cross-cutting, like `ProgressReporter`: the caller that needs it is an
application use case, and the implementation is infrastructure's.
"""
from __future__ import annotations

from types import TracebackType
from typing import Protocol


class UnitOfWork(Protocol):
    """A context manager whose body commits once, or not at all."""

    def __enter__(self) -> "UnitOfWork": ...

    def __exit__(self, exc_type: type[BaseException] | None,
                 exc: BaseException | None,
                 tb: TracebackType | None) -> bool | None: ...


class NullUnitOfWork:
    """The default: each repository commits on its own, as before."""

    def __enter__(self) -> "NullUnitOfWork":
        return self

    def __exit__(self, exc_type: type[BaseException] | None,
                 exc: BaseException | None,
                 tb: TracebackType | None) -> bool | None:
        return None
