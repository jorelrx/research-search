"""The active search configuration, read off its store at most once per TTL.

Every search asks for the configuration, so the common path is an in-memory
read: the store is hit when the cache is older than `ttl` (another process may
have activated a version) or after `invalidate()` (this process did).

The API never applies the schema, so the `search_config` table may be missing
on a version that was restarted on new code without `acervo infra start`: then
the read fails, a warning is logged and the process settings (`fallback`) are
used — with no version, since none was read — until the TTL lets the store be
tried again. A read that fails after one succeeded (Postgres restarting, a
pool with no free connection) keeps the last good configuration and its
version, logs, and tries the store again after `back_off` (5 s): one failed
read never swaps a stored configuration for the settings. An empty table gets
version 1 written from those settings, the same row provisioning writes. A
failure here never fails a search.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from domain.retrieval.ports import SearchConfigStore
from domain.retrieval.search_config import SearchParams

log = logging.getLogger(__name__)


@dataclass
class ActiveSearchConfig:
    """Implements domain.retrieval.ports.SearchConfigSource."""

    store: SearchConfigStore
    fallback: SearchParams
    ttl: float = 30.0
    clock: Callable[[], float] = time.monotonic
    # How soon a failed read is retried while the last good value answers.
    back_off: float = 5.0
    # (value, good until), swapped as one object so a lock-free reader never
    # pairs a new value with an old deadline.
    _cached: tuple[tuple[SearchParams, int | None], float] | None = field(
        default=None, init=False, repr=False, compare=False)
    # The last value the store gave; survives `invalidate()`.
    _good: tuple[SearchParams, int | None] | None = field(
        default=None, init=False, repr=False, compare=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False,
                                  repr=False, compare=False)

    def current(self) -> tuple[SearchParams, int | None]:
        cached = self._fresh()
        if cached is not None:
            return cached
        # One reader refreshes; the others never queue behind it while there
        # is any value to answer with — an expired one is a TTL late at worst.
        # Only a reader with nothing cached (first read, or just invalidated)
        # waits for the refresh.
        if not self._lock.acquire(blocking=False):
            stale = self._cached
            if stale is not None:
                return stale[0]
            self._lock.acquire()
        try:
            cached = self._fresh()             # another thread may have just read it
            if cached is not None:
                return cached
            value, lasts = self._read()
            self._cached = (value, self.clock() + lasts)
            return value
        finally:
            self._lock.release()

    def _read(self) -> tuple[tuple[SearchParams, int | None], float]:
        """The store's active configuration and how long it holds. A failure
        keeps the last good value, retried after `back_off`; with nothing
        ever read it is the settings, for a TTL. The store bounds its own
        wait (a connection timeout), so a refresh never holds the lock long."""
        try:
            cfg = self.store.active()
            if cfg is None:
                cfg = self.store.ensure_initial(self.fallback)
        except Exception as exc:                                  # noqa: BLE001
            if self._good is not None:
                log.warning("search config unavailable, keeping version %s: %s",
                            self._good[1], exc)
                return self._good, self.back_off
            log.warning("search config unavailable, using the settings: %s", exc)
            return (self.fallback, None), self.ttl
        self._good = (cfg.params, cfg.version)
        return self._good, self.ttl

    def invalidate(self) -> None:
        """The next `current()` reads the store again."""
        with self._lock:
            self._cached = None

    def _fresh(self) -> tuple[SearchParams, int | None] | None:
        cached = self._cached
        if cached is not None and self.clock() < cached[1]:
            return cached[0]
        return None
