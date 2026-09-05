"""Postgres implementation of shared.contracts.unit_of_work.UnitOfWork."""
from __future__ import annotations

from types import TracebackType

from infrastructure.persistence.postgres.connection import _current, pool


class PostgresUnitOfWork:
    """Binds one pooled connection for the duration of the block.

    Every `connect()` inside the block yields this connection and does not
    commit; the commit (or the rollback) happens once, here, on exit.
    """

    def __init__(self) -> None:
        self._cm = None
        self._connection = None
        self._token = None

    def __enter__(self) -> "PostgresUnitOfWork":
        self._cm = pool().connection()
        self._connection = self._cm.__enter__()
        self._token = _current.set(self._connection)
        return self

    def __exit__(self, exc_type: type[BaseException] | None,
                 exc: BaseException | None,
                 tb: TracebackType | None) -> bool | None:
        _current.reset(self._token)
        return self._cm.__exit__(exc_type, exc, tb)
