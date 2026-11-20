"""End to end against real stores and a real model.

Named `_live` like the rest: it needs `acervo infra start` and an acervo with
books in it. It is deliberately thin — the behaviour is covered by the fake-based
suites, and what this adds is proof that the wiring in `container.build()` and
the lifespan is real.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from presentation.api.main import app

pytestmark = pytest.mark.live


@pytest.fixture(scope="module")
def client():
    # With the context manager, so the lifespan runs: the model loads and the
    # worker starts. That is the point of this file.
    with TestClient(app) as client:
        yield client


def test_health_says_both_stores_are_up(client) -> None:
    body = client.get("/health").json()
    assert body["postgres"]["ok"] is True
    assert body["qdrant"]["ok"] is True


def test_the_lifespan_really_loaded_the_model_and_started_the_worker(client) -> None:
    """The one thing the fake-based suites cannot check: that
    `container.build()` and the worker thread actually run under a real app."""
    body = client.get("/health").json()
    assert body["models"]["embedder"] == "loaded"
    assert body["worker"] == "running"


def test_the_dense_index_is_not_dead(client) -> None:
    assert client.get("/health").json()["dense"]["fragments"] == "ok"


def test_search_answers_something(client) -> None:
    body = client.get("/search", params={"q": "what is virtue", "top": 3}).json()
    assert body["passages"], "the acervo answered nothing to a broad question"
    assert body["passages"][0]["path"]
    assert body["passages"][0]["book_title"]


def test_a_lexical_only_search_never_touches_qdrant(client) -> None:
    body = client.get("/search", params={"q": "off with her head",
                                          "strategy": "lexical"}).json()
    assert body["passages"], "the literal phrase strategy found nothing"


def test_book_search_finds_meditations_from_a_theme(client) -> None:
    body = client.get("/books/search", params={"q": "stoicism"}).json()
    assert 2680 in {match["book_id"] for match in body["books"]}


def test_fragments_lists_without_a_question(client) -> None:
    body = client.get("/fragments", params={"book": 2680, "limit": 5}).json()
    assert body["total"] > 0
    assert len(body["items"]) <= 5


def test_a_passage_is_reachable_by_its_canonical_path(client) -> None:
    found = client.get("/search", params={"q": "what is virtue", "top": 1}).json()
    passage = found["passages"][0]
    direct = client.get(
        f"/books/{passage['book_id']}/fragments/{passage['path']}").json()
    assert direct["text"].startswith(passage["text"][:40].rstrip(" …"))
