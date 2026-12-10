"""`GrowthClock`: one `growth_cycle` per day, after `daily_at`, only when enabled."""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from domain.growth.settings import GrowthSettings
from presentation.api import main
from presentation.api import worker as worker_module
from presentation.api.growth_clock import GrowthClock


class FakeStore:
    def __init__(self, enabled=True, daily_at="03:00", claimed=None):
        self.gs = GrowthSettings(enabled=enabled, daily_at=daily_at)
        self.claimed: set[date] = set(claimed or ())
        self.day_jobs: dict[date, str] = {}

    def get(self):
        return self.gs

    def claim_day(self, day):
        if day in self.claimed:
            return False
        self.claimed.add(day)
        return True

    def set_day_job(self, day, job_id):
        self.day_jobs[day] = job_id


class FakeJobs:
    def __init__(self):
        self.enqueued: list[tuple] = []

    def enqueue(self, kind, book_id, params):
        self.enqueued.append((kind, book_id, params))
        return f"job{len(self.enqueued)}"


def _at(hh, mm):
    return lambda: datetime(2026, 11, 28, hh, mm)


def test_a_disabled_clock_enqueues_nothing():
    store, jobs = FakeStore(enabled=False), FakeJobs()
    assert GrowthClock(store, jobs, now=_at(4, 0)).tick() is None
    assert jobs.enqueued == [] and store.claimed == set()


def test_nothing_before_the_hour():
    store, jobs = FakeStore(daily_at="03:00"), FakeJobs()
    assert GrowthClock(store, jobs, now=_at(2, 59)).tick() is None
    assert jobs.enqueued == [] and store.claimed == set()


def test_the_first_tick_after_the_hour_enqueues_and_claims_the_day():
    store, jobs = FakeStore(daily_at="03:00"), FakeJobs()
    assert GrowthClock(store, jobs, now=_at(3, 0)).tick() == "job1"
    day = date(2026, 11, 28)
    assert jobs.enqueued == [("growth_cycle", None, {"day": "2026-11-28"})]
    assert store.claimed == {day} and store.day_jobs == {day: "job1"}


def test_a_day_already_claimed_is_not_enqueued_again():
    store, jobs = FakeStore(), FakeJobs()
    clock = GrowthClock(store, jobs, now=_at(5, 30))
    assert clock.tick() == "job1"
    assert clock.tick() is None
    assert len(jobs.enqueued) == 1


def test_a_restart_after_the_hour_does_not_enqueue_a_second_cycle():
    store, jobs = FakeStore(claimed={date(2026, 11, 28)}), FakeJobs()
    assert GrowthClock(store, jobs, now=_at(9, 0)).tick() is None
    assert jobs.enqueued == []


def test_the_thread_ticks_and_swallows_errors(caplog):
    ticked = threading.Event()

    class Boom(FakeStore):
        def get(self):
            ticked.set()
            raise RuntimeError("postgres down")

    clock = GrowthClock(Boom(), FakeJobs(), now=_at(4, 0), interval=0.01)
    with caplog.at_level(logging.WARNING):
        clock.start()
        assert ticked.wait(2)
        clock.stop()
    assert "postgres down" in caplog.text
    assert not clock._thread.is_alive()


# --- the lifespan: the clock lives where the worker does ---------------------

EVENTS: list[str] = []


class FakeClock:
    def __init__(self, store, jobs):
        self.store, self.jobs = store, jobs

    def start(self):
        EVENTS.append("clock start")

    def stop(self):
        EVENTS.append("clock stop")


class FakeWorker:
    def __init__(self, store, registry, handlers):
        pass

    def recover(self):
        return 0

    def start(self):
        EVENTS.append("worker start")

    def stop(self, timeout=5.0):
        EVENTS.append("worker stop")


@pytest.fixture
def lifespan(monkeypatch):
    EVENTS.clear()
    saved = dict(main.app.state._state)
    monkeypatch.setattr(main, "GrowthClock", FakeClock)
    monkeypatch.setattr(worker_module, "JobWorker", FakeWorker)
    import presentation.api.handlers as handlers
    monkeypatch.setattr(handlers, "build_handlers", lambda container: {})
    monkeypatch.setattr(main, "JobRepository", lambda: "jobs")
    monkeypatch.setattr(main, "close_pool", lambda: None)
    monkeypatch.setattr(main, "settings", lambda: SimpleNamespace(
        warmup=False, preload_reranker=False, acervo_version="0.0.98"))

    def start(container, held=True):
        monkeypatch.setattr(main.composition, "build", lambda: container)
        monkeypatch.setattr(main, "WorkerLock", lambda: SimpleNamespace(
            acquire=lambda: held, release=lambda: None))
        return TestClient(main.app)

    yield start
    main.app.state._state.clear()
    main.app.state._state.update(saved)


def test_the_lock_holder_starts_the_clock_and_stops_it_before_the_worker(lifespan):
    store = object()
    with lifespan(SimpleNamespace(growth_settings=store)):
        clock = main.app.state.growth_clock
        assert (clock.store, clock.jobs) == (store, "jobs")
    assert EVENTS == ["worker start", "clock start", "clock stop", "worker stop"]


def test_a_standby_process_has_no_clock(lifespan):
    with lifespan(SimpleNamespace(growth_settings=object()), held=False):
        assert main.app.state.growth_clock is None
    assert EVENTS == []


def test_a_container_without_growth_settings_has_no_clock(lifespan):
    with lifespan(object()):
        assert main.app.state.growth_clock is None
    assert EVENTS == ["worker start", "worker stop"]
