"""Graph routes: link a book, rebuild everything, read a book's echoes."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from domain.jobs.job import JobKind
from domain.thoughts.echo import Echo
from presentation.api.main import app


class FakeStore:
    def __init__(self) -> None:
        self.enqueued: list[tuple] = []

    def enqueue(self, kind, book_id, params) -> str:
        self.enqueued.append((kind, book_id, params))
        return "j1"


class FakeReader:
    def for_book(self, book_id, limit):
        if book_id == 2:
            return [Echo("1:a", "2:b", 0.9), Echo("2:c", "3:d", 0.8)]
        return []


@pytest.fixture
def client(monkeypatch):
    from presentation.api.routers import graph
    store = FakeStore()
    monkeypatch.setattr(graph, "_store", lambda request: store)
    monkeypatch.setattr(graph, "_reader", lambda request: FakeReader())
    monkeypatch.setattr(graph, "_exists", lambda request, book_id: book_id == 2)
    client = TestClient(app)
    client.store = store
    return client


def test_link_enqueues_a_job(client) -> None:
    response = client.post("/books/2/link")
    assert response.status_code == 202
    assert client.store.enqueued == [(JobKind.LINK, 2, {})]


def test_link_unknown_book_is_404(client) -> None:
    response = client.post("/books/99/link")
    assert response.status_code == 404
    assert "/books/99/ingest" in response.json()["detail"]
    assert client.store.enqueued == []


def test_rebuild_enqueues_a_job(client) -> None:
    assert client.post("/admin/graph/rebuild").status_code == 202
    assert client.store.enqueued == [(JobKind.GRAPH_REBUILD, None, {})]


def test_echoes_are_oriented_to_the_requested_book(client) -> None:
    body = client.get("/books/2/echoes").json()
    assert body["book_id"] == 2
    assert body["echoes"] == [
        {"fragment": "2:b", "other": "1:a", "other_book_id": 1, "score": 0.9},
        {"fragment": "2:c", "other": "3:d", "other_book_id": 3, "score": 0.8},
    ]


def test_echoes_of_unlinked_book_is_empty_list(client) -> None:
    body = client.get("/books/5/echoes").json()
    assert body == {"book_id": 5, "echoes": []}
