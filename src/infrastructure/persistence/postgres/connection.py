"""PostgreSQL connection. Connects, nothing else."""
from __future__ import annotations

import contextvars
import threading
from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg_pool import ConnectionPool

from infrastructure.config.settings import settings

_pool: ConnectionPool | None = None
_pool_lock = threading.Lock()

_current: contextvars.ContextVar["psycopg.Connection | None"] = contextvars.ContextVar(
    "acervo_current_connection", default=None)


def pool() -> ConnectionPool:
    """One pool per process, opened on first use.

    The CLI pays for a pool of two it barely uses; the API would otherwise pay
    a TCP handshake and an auth round trip on every strategy, every hydration
    and every neighbour lookup.
    """
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = ConnectionPool(settings().postgres_dsn, min_size=1,
                                       max_size=settings().postgres_pool_size,
                                       open=True)
    return _pool


def close_pool() -> None:
    """Shut the pool down. Called from the API's lifespan and by tests."""
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def connect(*, timeout: float | None = None) -> Iterator[psycopg.Connection]:
    """Opens a transactional connection. Commit on success, rollback on error.

    Inside an open `PostgresUnitOfWork` this yields that unit's connection
    instead, without committing — the unit owns the transaction. Outside one
    the behaviour is what it always was, and callers still must not know a
    pool is underneath.

    `timeout` bounds the wait for a pooled connection (seconds); `None` keeps
    the pool's own default. Best-effort writers pass a short one.
    """
    joined = _current.get()
    if joined is not None:
        yield joined
        return
    with pool().connection(timeout=timeout) as conn:
        yield conn


def server_available() -> tuple[bool, str]:
    """(ok, description) for the *server*, through its maintenance database.

    What `acervo infra start` waits on: the selected version's database may
    not exist until provisioning creates it, and waiting on it would only
    ever time out.
    """
    try:
        with psycopg.connect(settings().postgres_admin_dsn,
                             connect_timeout=3) as connection:
            version = connection.execute("SELECT version()").fetchone()[0]
        return True, version.split(",")[0]
    except Exception as error:                                     # noqa: BLE001
        return False, str(error).strip().splitlines()[0]


def available() -> tuple[bool, str]:
    """(ok, description) — used by `acervo infra status`."""
    try:
        with psycopg.connect(settings().postgres_dsn, connect_timeout=3) as connection:
            version = connection.execute("SELECT version()").fetchone()[0]
        return True, version.split(",")[0]
    except Exception as error:                                     # noqa: BLE001
        return False, str(error).strip().splitlines()[0]
