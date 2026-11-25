"""Relation routes: enqueue a book, enqueue the backfill, read a summary."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from domain.jobs.job import JobKind
from presentation.api.main import app


class FakeStore:
    def __init__(self) -> None:
        self.enqueued: list[tuple] = []

    def enqueue(self, kind, book_id, params) -> str:
        self.enqueued.append((kind, book_id, params))
        return "j1"


class FakeRelations:
    def summary(self, book_id, limit=50):
        self.limit = limit
        return {"runs": [{"id": 1, "provider": "codex", "model": "m",
                          "prompt_version": "r1", "status": "completed",
                          "started_at": None, "finished_at": None,
                          "pairs_total": 2, "pairs_done": 2, "pairs_failed": 0,
                          "relations_kept": 1, "relations_rejected": 0,
                          "error": None}],
                "relations": [{"relation": "opposes", "echo_score": 0.7,
                               "note_pt": "n",
                               "a": {"book_id": 2, "path": "1.p1", "text_pt": "x",
                                     "quote": "q a"},
                               "b": {"book_id": 9, "path": "3.p2", "text_pt": "y",
                                     "quote": "q b"}}]}


@pytest.fixture
def client(monkeypatch):
    from presentation.api.routers import relations
    store, reader = FakeStore(), FakeRelations()
    monkeypatch.setattr(relations, "_store", lambda request: store)
    monkeypatch.setattr(relations, "_reader", lambda request: reader)
    monkeypatch.setattr(relations, "_exists", lambda request, book_id: book_id == 2)
    client = TestClient(app)
    client.store, client.reader = store, reader
    return client


def test_post_relate_enqueues(client) -> None:
    assert client.post("/books/2/relate", json={"force": True}).status_code == 202
    assert client.post("/books/2/relate").status_code == 202
    assert client.store.enqueued == [(JobKind.RELATE, 2, {"force": True}),
                                     (JobKind.RELATE, 2, {"force": False})]


def test_post_relate_unknown_book_is_404(client) -> None:
    assert client.post("/books/7/relate").status_code == 404
    assert client.store.enqueued == []


def test_post_backfill_enqueues(client) -> None:
    assert client.post("/admin/relations/backfill").status_code == 202
    assert client.store.enqueued == [(JobKind.RELATE_BACKFILL, None, {})]


def test_get_relations_reads_the_summary(client) -> None:
    response = client.get("/books/2/relations?limit=10")
    assert response.status_code == 200
    body = response.json()
    assert body["book_id"] == 2 and body["relations"][0]["b"]["path"] == "3.p2"
    assert body["runs"][0]["relations_kept"] == 1 and client.reader.limit == 10
    assert client.get("/books/7/relations").status_code == 404


def test_post_project_mind_enqueues(monkeypatch) -> None:
    from presentation.api.routers import graph
    store = FakeStore()
    monkeypatch.setattr(graph, "_store", lambda request: store)
    assert TestClient(app).post("/admin/mind/project").status_code == 202
    assert store.enqueued == [(JobKind.PROJECT_MIND, None, {})]
