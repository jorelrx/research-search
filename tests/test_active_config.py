"""ActiveSearchConfig: the active search configuration, read at most once per TTL."""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest
from psycopg_pool import PoolTimeout

from application.retrieval.active_config import ActiveSearchConfig
from domain.retrieval.search_config import SearchConfig, SearchParams

P1 = SearchParams.of(["dense", "lexical"], {"dense": 1.0, "lexical": 1.0}, 60, 0.05, 12)
P2 = SearchParams.of(["dense"], {"dense": 1.0}, 60, 0.05, 12)
P3 = SearchParams.of(["lexical"], {"lexical": 1.0}, 30, 0.05, 12)
CFG2 = SearchConfig(version=2, params=P2, origin="growth", active=True)
CFG3 = SearchConfig(version=3, params=P3, origin="user", active=True)


class Clock:
    def __init__(self, t: float):
        self.t = t

    def __call__(self) -> float:
        return self.t


class FakeStore:
    def __init__(self, active: SearchConfig | None = None, raises: Exception | None = None):
        self.active_cfg = active
        self.raises = raises
        self.calls: list[str] = []

    def active(self):
        self.calls.append("active")
        if self.raises is not None:
            raise self.raises
        return self.active_cfg

    def ensure_initial(self, params):
        self.calls.append("ensure_initial")
        self.active_cfg = SearchConfig(version=1, params=params, origin="env", active=True)
        return self.active_cfg


def test_the_active_config_is_read_once_per_ttl() -> None:
    clock = Clock(0.0)
    store = FakeStore(active=CFG2)
    cfg = ActiveSearchConfig(store, P1, ttl=30, clock=clock)
    assert cfg.current() == (CFG2.params, 2) and cfg.current() == (CFG2.params, 2)
    assert store.calls == ["active"]


def test_a_change_made_elsewhere_is_seen_after_the_ttl() -> None:
    clock = Clock(0.0)
    store = FakeStore(active=CFG2)
    cfg = ActiveSearchConfig(store, P1, 30, clock)
    cfg.current()
    store.active_cfg = CFG3
    clock.t = 29.9
    assert cfg.current()[1] == 2
    clock.t = 30.0
    assert cfg.current() == (P3, 3)


def test_invalidate_reads_the_store_again_at_once() -> None:
    clock = Clock(0.0)
    store = FakeStore(active=CFG2)
    cfg = ActiveSearchConfig(store, P1, 30, clock)
    assert cfg.current()[1] == 2
    store.active_cfg = CFG3
    cfg.invalidate()
    assert cfg.current() == (P3, 3)
    assert store.calls == ["active", "active"]


def test_an_empty_table_gets_version_one_from_the_fallback() -> None:
    store = FakeStore(active=None)
    assert ActiveSearchConfig(store, P1).current() == (P1, 1)
    assert store.calls == ["active", "ensure_initial"]


def test_a_missing_table_falls_back_to_the_settings_and_warns_once_per_ttl(caplog) -> None:
    caplog.set_level(logging.WARNING)
    clock = Clock(0.0)
    store = FakeStore(raises=RuntimeError("relation does not exist"))
    cfg = ActiveSearchConfig(store, P1, 30, clock)
    assert cfg.current() == (P1, None) and cfg.current() == (P1, None)
    assert sum("search config unavailable" in r.message for r in caplog.records) == 1
    assert store.calls == ["active"]
    # After the TTL the store is tried again: a table created meanwhile is seen.
    store.raises = None
    store.active_cfg = CFG2
    clock.t = 30.0
    assert cfg.current() == (P2, 2)


def test_a_failed_read_keeps_the_last_good_config_and_retries_after_a_back_off(caplog) -> None:
    caplog.set_level(logging.WARNING)
    clock = Clock(0.0)
    store = FakeStore(active=CFG2)
    cfg = ActiveSearchConfig(store, P1, 30, clock)
    assert cfg.current() == (P2, 2)
    store.raises = RuntimeError("connection refused")
    clock.t = 30.0
    # Never the settings once a version was read: the last good one stays.
    assert cfg.current() == (P2, 2)
    assert any("connection refused" in r.message for r in caplog.records)
    clock.t = 34.9
    assert cfg.current() == (P2, 2) and store.calls == ["active", "active"]
    store.raises = None
    store.active_cfg = CFG3
    clock.t = 35.0                                    # 5 s later, not a full TTL
    assert cfg.current() == (P3, 3) and store.calls == ["active"] * 3


def test_invalidate_keeps_the_last_good_config_for_a_read_that_fails() -> None:
    store = FakeStore(active=CFG2)
    cfg = ActiveSearchConfig(store, P1, 30, Clock(0.0))
    cfg.current()
    store.raises = RuntimeError("down")
    cfg.invalidate()
    assert cfg.current() == (P2, 2)


def test_a_failing_ensure_initial_also_falls_back(caplog) -> None:
    class ReadOnly(FakeStore):
        def ensure_initial(self, params):
            self.calls.append("ensure_initial")
            raise RuntimeError("permission denied")

    caplog.set_level(logging.WARNING)
    store = ReadOnly(active=None)
    assert ActiveSearchConfig(store, P1).current() == (P1, None)
    assert any("search config unavailable" in r.message for r in caplog.records)


class BlockingStore(FakeStore):
    """`active()` blocks on `release` from the `block_from`-th call on."""

    def __init__(self, active, block_from: int):
        super().__init__(active=active)
        self.block_from = block_from
        self.entered = threading.Event()
        self.release = threading.Event()

    def active(self):
        self.calls.append("active")
        if len(self.calls) >= self.block_from:
            self.entered.set()
            assert self.release.wait(5)
        return self.active_cfg


def test_an_expired_value_answers_while_another_reader_refreshes() -> None:
    clock = Clock(0.0)
    store = BlockingStore(CFG2, block_from=2)
    cfg = ActiveSearchConfig(store, P1, 30, clock)
    assert cfg.current()[1] == 2
    store.active_cfg = CFG3
    clock.t = 30.0                                      # expired
    with ThreadPoolExecutor(max_workers=1) as pool:
        refreshing = pool.submit(cfg.current)
        assert store.entered.wait(5)                    # the refresh holds the lock
        started = time.perf_counter()
        assert cfg.current() == (P2, 2)                 # the stale value, at once
        assert time.perf_counter() - started < 0.5
        store.release.set()
        assert refreshing.result(timeout=5) == (P3, 3)
    assert cfg.current() == (P3, 3) and store.calls == ["active", "active"]


def test_a_reader_with_nothing_cached_waits_for_the_refresh() -> None:
    store = BlockingStore(CFG2, block_from=1)
    cfg = ActiveSearchConfig(store, P1, 30, Clock(0.0))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(cfg.current)
        assert store.entered.wait(5)
        second = pool.submit(cfg.current)
        time.sleep(0.1)
        assert not second.done()                        # no value to answer with
        store.release.set()
        assert first.result(timeout=5) == second.result(timeout=5) == (P2, 2)
    assert store.calls == ["active"]


class _SlowPool:
    """A pool with no free connection: waits the asked timeout, then gives up."""

    def __init__(self):
        self.timeouts = []

    @contextmanager
    def connection(self, timeout=None):
        self.timeouts.append(timeout)
        if timeout is None:
            raise AssertionError("an unbounded wait for a connection")
        time.sleep(timeout)
        raise PoolTimeout(f"couldn't get a connection after {timeout} sec")
        yield  # pragma: no cover


def test_a_pool_with_no_free_connection_falls_back_within_the_bound(monkeypatch,
                                                                     caplog) -> None:
    from infrastructure.persistence.postgres import connection
    from infrastructure.persistence.postgres.repositories.search_config_repository import (
        READ_TIMEOUT, SearchConfigRepository)

    slow = _SlowPool()
    monkeypatch.setattr(connection, "pool", lambda: slow)
    caplog.set_level(logging.WARNING)
    cfg = ActiveSearchConfig(SearchConfigRepository(), P1)
    started = time.perf_counter()
    assert cfg.current() == (P1, None)
    assert time.perf_counter() - started < READ_TIMEOUT + 0.5
    assert READ_TIMEOUT == 1.0 and slow.timeouts == [1.0]
    assert any("search config unavailable" in r.message for r in caplog.records)


def test_writing_version_one_is_bounded_too(monkeypatch) -> None:
    from infrastructure.persistence.postgres import connection
    from infrastructure.persistence.postgres.repositories.search_config_repository import (
        SearchConfigRepository)

    slow = _SlowPool()
    monkeypatch.setattr(connection, "pool", lambda: slow)
    with pytest.raises(PoolTimeout):
        SearchConfigRepository().ensure_initial(P1)
    assert slow.timeouts == [1.0]
