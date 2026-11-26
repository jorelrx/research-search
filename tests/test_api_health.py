"""The first thing that answers over HTTP.

`/health` is the one endpoint that must work when the stores do not — it is how
you find out that they do not.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from presentation.api.main import app


@pytest.fixture
def client(monkeypatch) -> TestClient:
    """No lifespan: TestClient without a context manager skips startup, so no
    model loads and no worker thread spawns."""
    return TestClient(app)


def test_health_reports_both_stores(client, monkeypatch) -> None:
    from presentation.api.routers import health
    monkeypatch.setattr(health, "postgres_available", lambda: (True, "PostgreSQL 18.6"))
    monkeypatch.setattr(health, "qdrant_available", lambda: (True, "2 collections"))
    monkeypatch.setattr(health, "neo4j_available", lambda: (True, "connected"))
    monkeypatch.setattr(health, "_dense_sample", lambda: {"fragments": "ok", "books": "ok"})

    body = client.get("/health").json()
    assert body["postgres"]["ok"] is True
    assert body["qdrant"]["ok"] is True
    assert body["neo4j"] == {"ok": True, "detail": "connected"}
    assert body["dense"]["fragments"] == "ok"
    # No lifespan ran in this fixture, so nothing is loaded — and saying so is
    # exactly what the field is for.
    assert body["models"]["embedder"] == "not loaded"
    assert body["models"]["reranker"] == "deferred"
    assert body["worker"] == "not started"


def test_health_names_the_acervo_version_and_its_stores(client, monkeypatch) -> None:
    from infrastructure.config.settings import settings
    from presentation.api.routers import health
    monkeypatch.setattr(health, "postgres_available", lambda: (True, "PostgreSQL 18.6"))
    monkeypatch.setattr(health, "qdrant_available", lambda: (True, "2 collections"))
    monkeypatch.setattr(health, "_dense_sample", lambda: {})

    body = client.get("/health").json()

    s = settings()
    assert body["acervo"] == {
        "version": s.acervo_version,
        "database": s.postgres_database,
        "collections": {"fragments": s.fragments_collection,
                        "books": s.books_collection},
    }


def test_health_is_503_when_a_store_is_down(client, monkeypatch) -> None:
    from presentation.api.routers import health
    monkeypatch.setattr(health, "postgres_available", lambda: (False, "connection refused"))
    monkeypatch.setattr(health, "qdrant_available", lambda: (True, "2 collections"))
    monkeypatch.setattr(health, "_dense_sample", lambda: {})

    response = client.get("/health")
    assert response.status_code == 503
    assert "connection refused" in response.json()["postgres"]["detail"]


def test_health_stays_200_when_only_neo4j_is_down(client, monkeypatch) -> None:
    """The graph is derived: losing it must not take the acervo out of rotation."""
    from presentation.api.routers import health
    monkeypatch.setattr(health, "postgres_available", lambda: (True, "PostgreSQL 18.6"))
    monkeypatch.setattr(health, "qdrant_available", lambda: (True, "2 collections"))
    monkeypatch.setattr(health, "neo4j_available", lambda: (False, "refused"))
    monkeypatch.setattr(health, "_dense_sample", lambda: {})

    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["neo4j"] == {"ok": False, "detail": "refused"}


def test_health_says_whether_the_model_really_loaded(client, monkeypatch) -> None:
    from types import SimpleNamespace

    from presentation.api.routers import health
    monkeypatch.setattr(health, "postgres_available", lambda: (True, "pg"))
    monkeypatch.setattr(health, "qdrant_available", lambda: (True, "qd"))
    monkeypatch.setattr(health, "neo4j_available", lambda: (True, "neo"))
    monkeypatch.setattr(health, "_dense_sample", lambda: {})

    def models(container, reranker=None):
        monkeypatch.setattr(app.state, "container", container, raising=False)
        monkeypatch.setattr(app.state, "reranker", reranker, raising=False)
        return client.get("/health").json()["models"]

    cold = SimpleNamespace(embedding_model=SimpleNamespace(loaded=False))
    assert models(cold)["embedder"] == "not loaded"
    warm = SimpleNamespace(embedding_model=SimpleNamespace(loaded=True))
    assert models(warm)["embedder"] == "loaded"
    assert models(object())["embedder"] == "not loaded"
    assert models(warm, SimpleNamespace(loaded=False))["reranker"] == "deferred"
    assert models(warm, SimpleNamespace(loaded=True))["reranker"] == "loaded"
