"""The lifespan warms the embedder (and a preloaded reranker) before the
worker starts and before the first request: the API accepts connections hot
instead of letting the first search pay for the model's load."""
from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from presentation.api import main
from presentation.api import worker as worker_module

EVENTS: list[str] = []


class FakeModel:
    def __init__(self, error: Exception | None = None) -> None:
        self.queries: list[str] = []
        self.error = error
        self.loaded = False

    def encode_query(self, text):
        EVENTS.append("encode")
        self.queries.append(text)
        if self.error:
            raise self.error
        self.loaded = True
        return [0.1], {}


class FakeWorker:
    def __init__(self, store, registry, handlers) -> None:
        pass

    def recover(self) -> int:
        EVENTS.append("recover")
        return 0

    def start(self) -> None:
        EVENTS.append("start")

    def stop(self, timeout: float = 5.0) -> None:
        EVENTS.append("stop")


class FakeLock:
    def acquire(self) -> bool:
        return True

    def release(self) -> None:
        pass


class FakeReranker:
    created: list["FakeReranker"] = []

    def __init__(self, *args, **kwargs) -> None:
        self.calls: list[tuple] = []
        self.loaded = False
        FakeReranker.created.append(self)

    def score(self, question, texts):
        self.calls.append((question, list(texts)))
        self.loaded = True
        return [0.5 for _ in texts]


@pytest.fixture
def lifespan(monkeypatch):
    EVENTS.clear()
    FakeReranker.created.clear()
    saved = dict(main.app.state._state)
    monkeypatch.setattr(worker_module, "JobWorker", FakeWorker)
    import presentation.api.handlers as handlers
    monkeypatch.setattr(handlers, "build_handlers", lambda container: {})
    monkeypatch.setattr(main, "WorkerLock", FakeLock)
    monkeypatch.setattr(main, "JobRepository", lambda: object())
    monkeypatch.setattr(main, "close_pool", lambda: None)
    import infrastructure.embeddings.bge_reranker as bge_reranker
    monkeypatch.setattr(bge_reranker, "BgeReranker", FakeReranker)
    from presentation.api.routers import health
    monkeypatch.setattr(health, "postgres_available", lambda: (True, "pg"))
    monkeypatch.setattr(health, "qdrant_available", lambda: (True, "qd"))
    monkeypatch.setattr(health, "neo4j_available", lambda: (True, "neo"))
    monkeypatch.setattr(health, "_dense_sample", lambda: {})

    def start(container, warmup=True, preload_reranker=False):
        monkeypatch.setattr(main.composition, "build", lambda: container)
        monkeypatch.setattr(main, "settings", lambda: SimpleNamespace(
            warmup=warmup, preload_reranker=preload_reranker, acervo_version="1.1.0"))
        return TestClient(main.app)

    yield start
    main.app.state._state.clear()
    main.app.state._state.update(saved)


def test_lifespan_encodes_one_query_before_the_worker_starts(lifespan) -> None:
    model = FakeModel()
    with lifespan(SimpleNamespace(embedding_model=model)) as client:
        client.get("/health")
    assert EVENTS[:3] == ["encode", "recover", "start"]
    assert model.queries == ["warm-up"]


@pytest.mark.parametrize("warmup,calls", [(True, 1), (False, 0)])
def test_warmup_switch(lifespan, warmup, calls) -> None:
    model = FakeModel()
    with lifespan(SimpleNamespace(embedding_model=model), warmup=warmup):
        pass
    assert len(model.queries) == calls


def test_warmup_failure_does_not_stop_startup(lifespan, caplog) -> None:
    model = FakeModel(error=RuntimeError("no model files"))
    with caplog.at_level(logging.WARNING, logger=main.__name__):
        with lifespan(SimpleNamespace(embedding_model=model)) as client:
            assert client.get("/health").status_code == 200
    assert "warm-up failed" in caplog.text


def test_preload_reranker_scores_one_pair(lifespan) -> None:
    with lifespan(SimpleNamespace(embedding_model=FakeModel()), preload_reranker=True) as c:
        body = c.get("/health").json()
    assert len(FakeReranker.created) == 1
    assert FakeReranker.created[0].calls == [("warm-up", ["warm-up"])]
    assert body["models"]["reranker"] == "loaded"


def test_container_without_a_model_is_skipped(lifespan, caplog) -> None:
    with caplog.at_level(logging.WARNING, logger=main.__name__):
        with lifespan(object()) as client:
            assert client.get("/health").status_code == 200
    assert "warm-up" not in caplog.text
    assert EVENTS[:2] == ["recover", "start"]
