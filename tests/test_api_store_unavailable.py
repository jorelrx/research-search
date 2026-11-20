"""A Postgres or Qdrant outage must surface as 503, not a bare 500.

The design spec's error-contract table has an unscoped row — "Postgres ou
Qdrant fora -> 503" — but before this fix only `/search` had any handling for
it (its own bespoke, partial-failure-aware 503 inside `SearchAcervo`). Every
other route let a raw connection failure bubble up as an unhandled 500 with a
stack trace. These tests exercise the two global exception handlers
registered in `presentation/api/main.py` directly, by making a fake
repository raise the same exception type a real connection failure raises.
"""
from __future__ import annotations

import psycopg
import pytest
from fastapi.testclient import TestClient
from qdrant_client.http.exceptions import ResponseHandlingException

from presentation.api.main import app


class _BrokenPostgresBooks:
    def list_all(self):
        raise psycopg.OperationalError("connection to server failed")


class _BrokenQdrantBooks:
    def list_all(self):
        raise ResponseHandlingException("timed out")


@pytest.fixture
def client():
    return TestClient(app, raise_server_exceptions=False)


def test_a_postgres_outage_is_a_503_not_a_500(client, monkeypatch) -> None:
    from presentation.api.routers import books
    monkeypatch.setattr(books, "_books", lambda request: _BrokenPostgresBooks())

    response = client.get("/books")

    assert response.status_code == 503
    body = response.json()
    assert "postgres" in body["detail"].lower()


def test_a_qdrant_outage_is_a_503_not_a_500(client, monkeypatch) -> None:
    from presentation.api.routers import books
    monkeypatch.setattr(books, "_books", lambda request: _BrokenQdrantBooks())

    response = client.get("/books")

    assert response.status_code == 503
    body = response.json()
    assert "qdrant" in body["detail"].lower()


class _BrokenNeo4jReader:
    def __init__(self, error) -> None:
        self.error = error

    def for_book(self, book_id, limit):
        raise self.error


@pytest.mark.parametrize("error_type", ["ServiceUnavailable", "SessionExpired"])
def test_a_neo4j_outage_is_a_503_not_a_500(client, monkeypatch,
                                           error_type) -> None:
    from neo4j import exceptions
    from presentation.api.routers import graph
    error = getattr(exceptions, error_type)("Couldn't connect to localhost:7687")
    monkeypatch.setattr(graph, "_reader", lambda request: _BrokenNeo4jReader(error))

    response = client.get("/books/2/echoes")

    assert response.status_code == 503
    assert "neo4j" in response.json()["detail"].lower()
