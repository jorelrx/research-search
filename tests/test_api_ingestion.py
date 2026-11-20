"""Mutation endpoints. Long work returns 202 and a job; short work answers."""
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


class FakeRemove:
    def __init__(self) -> None:
        self.removed: list[int] = []

    def __call__(self, book_id) -> None:
        self.removed.append(book_id)


@pytest.fixture
def client(monkeypatch):
    from presentation.api.routers import ingestion
    store, remove = FakeStore(), FakeRemove()
    monkeypatch.setattr(ingestion, "_store", lambda request: store)
    monkeypatch.setattr(ingestion, "_remove", lambda request: remove)
    monkeypatch.setattr(ingestion, "_exists", lambda request, book_id: book_id == 2680)
    client = TestClient(app)
    client.store, client.remove = store, remove
    return client


def test_ingest_returns_202_and_a_job(client) -> None:
    response = client.post("/books/2680/ingest", json={"reingest": True})
    assert response.status_code == 202
    body = response.json()
    assert body["job_id"] == "j1"
    assert body["events"].endswith("/jobs/j1/events")
    assert client.store.enqueued[0] == (JobKind.INGEST, 2680, {
        "reingest": True, "allow_low_coverage": False})


def test_ingest_defaults_reingest_to_false(client) -> None:
    client.post("/books/2680/ingest")
    assert client.store.enqueued[0][2] == {
        "reingest": False, "allow_low_coverage": False}


def test_accepting_low_coverage_is_independent_of_reingest(client):
    client.post("/books/2680/ingest", json={"allow_low_coverage": True})
    assert client.store.enqueued[0][2] == {
        "reingest": False, "allow_low_coverage": True}


def test_reindex_refuses_a_book_that_was_never_ingested(client) -> None:
    """A rebuild reads the text Postgres holds. With no text there is nothing
    to rebuild, and enqueueing would fail minutes later instead of now."""
    assert client.post("/books/999999/reindex").status_code == 404


def test_reindex_returns_202_for_an_ingested_book(client) -> None:
    response = client.post("/books/2680/reindex")
    assert response.status_code == 202
    assert client.store.enqueued[0][0] == JobKind.REINDEX


def test_delete_is_synchronous(client) -> None:
    """Two deletes, one per store. Nothing to watch."""
    response = client.delete("/books/2680")
    assert response.status_code == 200
    assert client.remove.removed == [2680]


def test_deleting_an_unknown_book_is_404(client) -> None:
    assert client.delete("/books/999999").status_code == 404


def test_backfill_returns_202_and_a_job(client) -> None:
    response = client.post("/admin/book-vectors/backfill")
    assert response.status_code == 202
    kind, book_id, params = client.store.enqueued[0]
    assert (kind, book_id, params) == (JobKind.BACKFILL, None, {"all": False})
