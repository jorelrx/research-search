"""Book-level search matches cataloguing, not content — and says so by
returning the subjects that made the match visible."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from domain.documents.book import Book, BookMetadata
from domain.retrieval.result import BookHit
from presentation.api.main import app


class FakeVectors:
    def __init__(self, hits=None) -> None:
        self.hits = hits if hits is not None else [BookHit(book_id=2680, score=0.71)]
        self.filters = None

    def search(self, dense, sparse, filters, limit=20):
        self.filters = filters
        return list(self.hits)


class FakeModel:
    def encode_query(self, text):
        return [0.1] * 4, {1: 0.5}


class FakeBooks:
    def get(self, book_id):
        return Book(id=2680, work_key="k", title="Meditations", gutenberg_url="https://x")

    def metadata_for(self, book_id):
        return BookMetadata(id=2680, title="Meditations", subtitle="",
                            authors=["Marcus Aurelius"],
                            subjects=["Ethics", "Stoics"], languages=["en"])

    def catalogue_for(self, book_id):
        """Languages/subjects now come from the catalogue read, not the
        (parser-provenance-free) `Book` row itself — kept in the fake's own
        state, the same data `metadata_for` already carries above."""
        return {"shelves": [], "subjects": ["Ethics", "Stoics"], "languages": ["en"],
                "summaries": [], "formats": {}, "editors": []}


class FakeDivisions:
    def search_titles(self, query, limit, book_id=None):
        return [{"book_id": 2680, "path": "2", "title": "Book II",
                 "book_title": "Meditations", "rank": 0.6}]

    def stopword_configs(self, query, book_id=None):
        return []


@pytest.fixture
def client(monkeypatch):
    from presentation.api.routers import discovery
    monkeypatch.setattr(discovery, "_book_vectors", lambda request: FakeVectors())
    monkeypatch.setattr(discovery, "_model", lambda request: FakeModel())
    monkeypatch.setattr(discovery, "_books", lambda request: FakeBooks())
    monkeypatch.setattr(discovery, "_divisions", lambda request: FakeDivisions())
    return TestClient(app)


def test_book_search_returns_books_with_their_subjects_visible(client) -> None:
    body = client.get("/books/search", params={"q": "estoicismo"}).json()
    match = body["books"][0]
    assert match["book_id"] == 2680
    assert match["title"] == "Meditations"
    assert match["authors"] == ["Marcus Aurelius"]
    assert match["subjects"] == ["Ethics", "Stoics"]
    assert match["score"] == pytest.approx(0.71)


def test_book_search_never_returns_passages(client) -> None:
    """It matches cataloguing. Passages are /search's job, and conflating the
    two would hide which of the two questions was actually answered."""
    body = client.get("/books/search", params={"q": "estoicismo"}).json()
    assert "passages" not in body
    assert "text" not in body["books"][0]


def test_book_search_passes_its_filters_down(client, monkeypatch) -> None:
    from presentation.api.routers import discovery
    vectors = FakeVectors()
    monkeypatch.setattr(discovery, "_book_vectors", lambda request: vectors)
    client.get("/books/search", params={"q": "x", "language": "en", "author": "Plato"})
    assert vectors.filters.language == "en"
    assert vectors.filters.authors == ["Plato"]


def test_book_search_with_no_match_is_200_and_empty(client, monkeypatch) -> None:
    from presentation.api.routers import discovery
    monkeypatch.setattr(discovery, "_book_vectors", lambda request: FakeVectors(hits=[]))
    response = client.get("/books/search", params={"q": "quantum chromodynamics"})
    assert response.status_code == 200
    assert response.json()["books"] == []


def test_division_search_finds_chapters_by_title(client) -> None:
    body = client.get("/divisions/search", params={"q": "Book II"}).json()
    assert body["divisions"][0]["title"] == "Book II"
    assert body["divisions"][0]["book_title"] == "Meditations"


def test_a_missing_question_is_a_422(client) -> None:
    assert client.get("/books/search").status_code == 422
