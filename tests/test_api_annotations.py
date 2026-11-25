"""Annotation routes: enqueue a book, enqueue the backfill, read a summary."""
from __future__ import annotations

from datetime import datetime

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


class FakeAnnotations:
    def summary(self, book_id, limit=50):
        if book_id == 2:
            return {
                "runs": [{"id": 1, "provider": "codex", "model": "m",
                          "prompt_version": "a1", "status": "completed",
                          "started_at": datetime(2026, 11, 20, 10, 0),
                          "finished_at": None, "fragments_total": 3,
                          "fragments_done": 3, "fragments_failed": 0,
                          "concepts_kept": 2, "claims_kept": 1,
                          "quotes_rejected": 0, "error": None}],
                "fragments": {"ok": 3, "error": 0},
                "concepts": [{"label_en": "free will", "label_pt": "livre-arbítrio",
                              "fragments": 2}],
                "claims": [{"path": "1.1", "text_pt": "t", "stance": "asserts",
                            "speaker": "author", "speaker_name": None,
                            "quote": "a literal quote here", "concepts": ["free will"]}],
            }
        return {"runs": [], "fragments": {"ok": 0, "error": 0},
                "concepts": [], "claims": []}


@pytest.fixture
def client(monkeypatch):
    from presentation.api.routers import annotations
    store = FakeStore()
    monkeypatch.setattr(annotations, "_store", lambda request: store)
    monkeypatch.setattr(annotations, "_reader", lambda request: FakeAnnotations())
    monkeypatch.setattr(annotations, "_exists",
                        lambda request, book_id: book_id in (2, 5))
    client = TestClient(app)
    client.store = store
    return client


def test_post_annotate_enqueues(client) -> None:
    response = client.post("/books/2/annotate", json={"force": True})
    assert response.status_code == 202
    assert response.json()["job_id"] == "j1"
    assert client.store.enqueued == [(JobKind.ANNOTATE, 2, {"force": True})]


def test_post_annotate_without_body_defaults_force_false(client) -> None:
    assert client.post("/books/2/annotate").status_code == 202
    assert client.store.enqueued == [(JobKind.ANNOTATE, 2, {"force": False})]


def test_post_annotate_passes_paths(client) -> None:
    response = client.post("/books/2/annotate", json={"paths": ["1.f1", "2.f3"]})
    assert response.status_code == 202
    assert client.store.enqueued == [
        (JobKind.ANNOTATE, 2, {"force": False, "paths": ["1.f1", "2.f3"]})]


def test_post_annotate_rejects_paths_that_are_not_a_list(client) -> None:
    assert client.post("/books/2/annotate", json={"paths": "1.f1"}).status_code == 422
    assert client.store.enqueued == []


def test_post_annotate_unknown_book_is_404(client) -> None:
    assert client.post("/books/99/annotate").status_code == 404
    assert client.store.enqueued == []


def test_post_backfill_enqueues(client) -> None:
    assert client.post("/admin/annotations/backfill").status_code == 202
    assert client.store.enqueued == [(JobKind.ANNOTATE_BACKFILL, None, {})]


def test_get_annotations_returns_the_summary(client) -> None:
    body = client.get("/books/2/annotations").json()
    assert body["book_id"] == 2
    assert body["runs"][0]["started_at"].startswith("2026-11-20T10:00")
    assert body["concepts"][0]["label_en"] == "free will"
    assert body["claims"][0]["concepts"] == ["free will"]


def test_get_annotations_empty_book_is_200(client) -> None:
    response = client.get("/books/5/annotations")
    assert response.status_code == 200
    assert response.json() == {"book_id": 5, "runs": [],
                               "fragments": {"ok": 0, "error": 0},
                               "concepts": [], "claims": []}


def test_get_annotations_unknown_book_is_404(client) -> None:
    assert client.get("/books/99/annotations").status_code == 404


def test_post_resolve_concepts_enqueues(client) -> None:
    assert client.post("/admin/concepts/resolve").status_code == 202
    assert client.post("/admin/concepts/resolve",
                       json={"dry_run": True}).status_code == 202
    assert client.store.enqueued == [
        (JobKind.RESOLVE_CONCEPTS, None, {"dry_run": False}),
        (JobKind.RESOLVE_CONCEPTS, None, {"dry_run": True})]
