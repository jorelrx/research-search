"""One job worker per acervo version, enforced by Postgres.

At startup the worker requeues every `running` job (`requeue_running`): right
for the process that died, wrong for a second process on the same version,
which would steal the first one's job. Whoever runs the worker holds a
session-level advisory lock on the version's database for the life of the
process; a second process fails to take it and stays a standby (reads and
enqueues, never claims).

The lock lives on its own connection, outside the pool: a pooled connection
goes back to the pool and the lock with it. Each version has its own
database, so one constant key is one lock per version.
"""
from __future__ import annotations

import logging

import psycopg

from infrastructure.config.settings import settings

logger = logging.getLogger(__name__)

# Any bigint works; this one is "acervo" in ASCII.
WORKER_LOCK_KEY = 0x6163_6572_766F


class WorkerLock:
    def __init__(self, dsn: str | None = None, key: int = WORKER_LOCK_KEY) -> None:
        self.dsn = dsn
        self.key = key
        self._connection: psycopg.Connection | None = None

    def acquire(self) -> bool:
        """True if this process now holds the lock. Never waits."""
        if self._connection is not None:
            return True
        connection = psycopg.connect(self.dsn or settings().postgres_dsn,
                                     autocommit=True, connect_timeout=5)
        try:
            held = connection.execute(
                "SELECT pg_try_advisory_lock(%s)", (self.key,)).fetchone()[0]
        except BaseException:
            connection.close()
            raise
        if not held:
            connection.close()
            return False
        self._connection = connection
        return True

    def release(self) -> None:
        """Closing the session releases a session-level lock."""
        if self._connection is not None:
            try:
                self._connection.close()
            except Exception:                                      # noqa: BLE001
                logger.exception("closing the worker lock connection failed")
            self._connection = None
