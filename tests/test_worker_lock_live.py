"""WorkerLock against the real Postgres: two holders on one database exclude
each other, and closing the holder frees the lock.

A key of its own, not WORKER_LOCK_KEY: the test must never block (or be
blocked by) a real `acervo-api` running on the same version."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from infrastructure.persistence.postgres.worker_lock import WORKER_LOCK_KEY, WorkerLock

TEST_KEY = 990_001


def test_two_locks_on_the_same_database_exclude_each_other() -> None:
    assert TEST_KEY != WORKER_LOCK_KEY
    first, second = WorkerLock(key=TEST_KEY), WorkerLock(key=TEST_KEY)
    try:
        assert first.acquire() is True
        assert first.acquire() is True        # idempotent for its holder
        assert second.acquire() is False
        first.release()
        assert second.acquire() is True       # freed when the session closed
    finally:
        first.release()
        second.release()
