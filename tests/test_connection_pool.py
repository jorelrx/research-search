"""The pool exists so a server does not pay a handshake per query.

`connect()` keeps its signature on purpose: fifteen call sites depend on it,
and none of them should learn that a pool appeared underneath.
"""
from __future__ import annotations

import inspect
import threading
import pytest
from concurrent.futures import ThreadPoolExecutor

from infrastructure.persistence.postgres import connection


@pytest.fixture(autouse=True)
def fake_pool(monkeypatch):
    """Exercise pool creation/locking without opening background connections."""
    class Pool:
        def __init__(self, *args, **kwargs):
            pass

        def close(self):
            pass

    connection.close_pool()
    monkeypatch.setattr(connection, "ConnectionPool", Pool)
    yield
    connection.close_pool()


def test_connect_signature_only_adds_an_optional_timeout() -> None:
    params = inspect.signature(connection.connect).parameters
    assert list(params) == ["timeout"] and params["timeout"].default is None


def test_connect_passes_its_timeout_to_the_pool(monkeypatch) -> None:
    from contextlib import nullcontext
    seen = {}

    class Pool:
        def connection(self, timeout=None):
            seen["timeout"] = timeout
            return nullcontext("conn")

    monkeypatch.setattr(connection, "pool", lambda: Pool())
    with connection.connect(timeout=0.7):
        pass
    assert seen["timeout"] == 0.7


def test_pool_is_created_once() -> None:
    connection.close_pool()
    first = connection.pool()
    second = connection.pool()
    assert first is second


def test_pool_is_thread_safe() -> None:
    """Concurrent threads all get the same pool instance (no leak on cold start)."""
    connection.close_pool()
    pools: list[object] = []
    lock = threading.Lock()

    def get_pool() -> None:
        p = connection.pool()
        with lock:
            pools.append(p)

    # Spin up multiple threads that all call pool() concurrently
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = [executor.submit(get_pool) for _ in range(8)]
        for future in futures:
            future.result()

    # All threads should have gotten the same pool instance
    assert len(pools) == 8
    first_pool = pools[0]
    assert all(p is first_pool for p in pools), "All threads must get the same pool instance"


def test_available_does_not_use_the_pool() -> None:
    """A health check must see a sick Postgres, not a healthy pool."""
    source = inspect.getsource(connection.available)
    assert "pool" not in source
