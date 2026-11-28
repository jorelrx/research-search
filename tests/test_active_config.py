"""ActiveSearchConfig: the active search configuration, read at most once per TTL."""
from __future__ import annotations

import logging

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


def test_a_failing_ensure_initial_also_falls_back(caplog) -> None:
    class ReadOnly(FakeStore):
        def ensure_initial(self, params):
            self.calls.append("ensure_initial")
            raise RuntimeError("permission denied")

    caplog.set_level(logging.WARNING)
    store = ReadOnly(active=None)
    assert ActiveSearchConfig(store, P1).current() == (P1, None)
    assert any("search config unavailable" in r.message for r in caplog.records)
