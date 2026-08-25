"""Catalogue and navigation, over fake repositories.

`/fragments` is the filter-only path: no question, therefore no vector,
therefore no model touched. That is a behaviour worth asserting, not just a
performance note.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from domain.chunking.fragment import Fragment
from domain.documents.book import Book
from presentation.api.main import app


def _fragment(path: str = "2.1.p3") -> Fragment:
    return Fragment(
        book_id=2680, path=path, division_path="2.1", work_key="meditations|marcus",
        global_order=41, breadcrumb="Book II > 1", text="Begin the morning...",
        type="prose", role="content", voice="author", language="en", word_count=4)


def _book() -> Book:
    return Book(id=2680, work_key="meditations|marcus", title="Meditations",
                languages=["en"], subjects=["Ethics", "Stoics"], coverage=0.97)


class FakeBooks:
    def list_all(self):
        return [_book()]

    def get(self, book_id):
        return _book() if book_id == 2680 else None


class FakeFragments:
    def for_book(self, book_id):
        return [_fragment()]

    def page(self, filters, limit, offset):
        return 1, [_fragment()]

    def one(self, book_id, path):
        return _fragment(path) if book_id == 2680 else None

    def neighbours(self, book_id, global_order, radius):
        return [_fragment("2.1.p2"), _fragment("2.1.p4")]


class FakeDivisions:
    def tree(self, book_id):
        return [{"path": "2", "title": "Book II", "depth": 0, "role": "content",
                 "fragment_count": 12, "word_count": 3400, "children": []}]

    def search_titles(self, query, limit):
        return [{"book_id": 2680, "path": "2", "title": "Book II", "rank": 0.6}]


@pytest.fixture
def client(monkeypatch):
    # Patched per module, not in a loop: `fragments` defines only `_fragments`,
    # and monkeypatch.setattr raises on an attribute the module does not have.
    from presentation.api.routers import books, fragments
    monkeypatch.setattr(books, "_books", lambda request: FakeBooks())
    monkeypatch.setattr(books, "_fragments", lambda request: FakeFragments())
    monkeypatch.setattr(books, "_divisions", lambda request: FakeDivisions())
    monkeypatch.setattr(books, "_stage_of", lambda book_id: "completed")
    monkeypatch.setattr(books, "_dense_of", lambda book_id: "ok")
    monkeypatch.setattr(fragments, "_fragments", lambda request: FakeFragments())
    return TestClient(app)


def test_books_lists_what_is_ingested(client) -> None:
    body = client.get("/books").json()
    assert body["books"][0]["id"] == 2680
    assert body["books"][0]["stage"] == "completed"
    assert body["books"][0]["dense"] == "ok"


def test_book_detail_carries_subjects_and_coverage(client) -> None:
    body = client.get("/books/2680").json()
    assert body["subjects"] == ["Ethics", "Stoics"]
    assert body["coverage"] == pytest.approx(0.97)


def test_an_unknown_book_is_404(client) -> None:
    assert client.get("/books/999999").status_code == 404


def test_divisions_returns_the_chapter_tree(client) -> None:
    body = client.get("/books/2680/divisions").json()
    assert body["divisions"][0]["title"] == "Book II"


def test_one_passage_by_path_carries_its_neighbours(client) -> None:
    body = client.get("/books/2680/fragments/2.1.p3").json()
    assert body["path"] == "2.1.p3"
    assert len(body["neighbours"]) == 2


def test_fragments_filters_without_a_question(client) -> None:
    body = client.get("/fragments", params={"book": 2680, "role": "content"}).json()
    assert body["total"] == 1
    assert body["items"][0]["path"] == "2.1.p3"


def test_fragments_never_touches_the_embedding_model(client) -> None:
    """No `q` means no vector to produce. If this ever reaches the container's
    model, a filter-only listing has started paying for a search."""
    from presentation.api.routers import fragments
    import inspect
    source = inspect.getsource(fragments)
    assert "embedding" not in source
    assert "prepare_query" not in source
