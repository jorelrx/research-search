"""The lifespan runs the worker only where the version's worker lock is held."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from presentation.api import main
from presentation.api import worker as worker_module


class FakeLock:
    instances: list["FakeLock"] = []

    def __init__(self, held: bool) -> None:
        self.held = held
        self.released = False
        FakeLock.instances.append(self)

    def acquire(self) -> bool:
        return self.held

    def release(self) -> None:
        self.released = True


class FakeWorker:
    created: list["FakeWorker"] = []

    def __init__(self, store, registry, handlers) -> None:
        self.events: list[str] = []
        FakeWorker.created.append(self)

    def recover(self) -> int:
        self.events.append("recover")
        return 0

    def start(self) -> None:
        self.events.append("start")

    def stop(self, timeout: float = 5.0) -> None:
        self.events.append("stop")


@pytest.fixture
def fakes(monkeypatch):
    FakeLock.instances.clear()
    FakeWorker.created.clear()
    monkeypatch.setattr(worker_module, "JobWorker", FakeWorker)
    import presentation.api.handlers as handlers
    monkeypatch.setattr(handlers, "build_handlers", lambda container: {})

    def use(held: bool) -> None:
        monkeypatch.setattr(main, "WorkerLock", lambda: FakeLock(held))
    return use


def _state():
    return SimpleNamespace(container=object(), jobs=object(), registry=object())


def test_lock_holder_recovers_then_starts_the_worker(fakes) -> None:
    fakes(True)
    state = _state()
    main._start_worker(state)
    assert [w.events for w in FakeWorker.created] == [["recover", "start"]]
    assert state.worker is FakeWorker.created[0]
    assert state.worker_status == "running"


def test_without_the_lock_nothing_is_recovered_or_started(fakes, caplog) -> None:
    fakes(False)
    state = _state()
    with caplog.at_level("WARNING", logger=main.__name__):
        main._start_worker(state)
    assert FakeWorker.created == []          # requeue_running never ran
    assert state.worker is None
    assert state.worker_status == main.STANDBY
    assert "worker lock" in caplog.text


@pytest.fixture
def clean_app_state():
    """The app is module-level: what a lifespan leaves on app.state must not
    reach the lifespan-less clients of other test files."""
    saved = dict(main.app.state._state)
    yield
    main.app.state._state.clear()
    main.app.state._state.update(saved)


@pytest.mark.parametrize("held", [True, False])
def test_lifespan_reports_the_worker_and_releases_the_lock(fakes, monkeypatch,
                                                           clean_app_state,
                                                           held) -> None:
    fakes(held)
    monkeypatch.setattr(main.composition, "build", lambda: object())
    monkeypatch.setattr(main, "JobRepository", lambda: object())
    monkeypatch.setattr(main, "close_pool", lambda: None)
    from presentation.api.routers import health
    monkeypatch.setattr(health, "postgres_available", lambda: (True, "pg"))
    monkeypatch.setattr(health, "qdrant_available", lambda: (True, "qd"))
    monkeypatch.setattr(health, "neo4j_available", lambda: (True, "neo"))
    monkeypatch.setattr(health, "_dense_sample", lambda: {})

    with TestClient(main.app) as client:
        body = client.get("/health").json()
    assert body["worker"] == ("running" if held else main.STANDBY)
    assert FakeLock.instances[0].released
    if held:
        assert FakeWorker.created[0].events == ["recover", "start", "stop"]
