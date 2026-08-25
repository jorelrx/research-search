"""The pool exists so a server does not pay a handshake per query.

`connect()` keeps its signature on purpose: fifteen call sites depend on it,
and none of them should learn that a pool appeared underneath.
"""
from __future__ import annotations

import inspect

from infrastructure.persistence.postgres import connection


def test_connect_signature_is_unchanged() -> None:
    assert list(inspect.signature(connection.connect).parameters) == []


def test_pool_is_created_once() -> None:
    connection.close_pool()
    first = connection.pool()
    second = connection.pool()
    assert first is second


def test_available_does_not_use_the_pool() -> None:
    """A health check must see a sick Postgres, not a healthy pool."""
    source = inspect.getsource(connection.available)
    assert "pool" not in source
