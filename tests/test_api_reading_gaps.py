"""Small reading gaps (Fase 4a, Task 6): a whole division through `/fragments`,
and a title query made only of stopwords saying so instead of matching
nothing in silence. Fake repositories; no database."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from domain.chunking.fragment import Fragment
from presentation.api.main import app


def _fragment(path: str, indexable: bool = True) -> Fragment:
    return Fragment(
        book_id=57628, path=path, division_path=path.rsplit(".", 1)[0],
        work_key="principles|james", global_order=1, breadcrumb="Habit",
        text="Habit is the enormous fly-wheel of society.", type="prose",
        role="content", voice="author", language="en", word_count=8,
        indexable=indexable)


class FakeFragments:
    def __init__(self) -> None:
        self.pages: list[dict] = []

    def page(self, filters, limit, offset, division=None):
        self.pages.append({"books": filters.books, "division": division})
        return 2, [_fragment("2.2.24.f15"), _fragment("2.2.24.f16", indexable=False)]

    def has_division(self, book_id, path):
        return (book_id, path) == (57628, "2.2.24")


class FakeDivisions:
    def __init__(self, rows=(), stopwords=()) -> None:
        self.rows = list(rows)
        self.stopwords = list(stopwords)

    def search_titles(self, query, limit=20, book_id=None):
        return list(self.rows)

    def stopword_configs(self, query, book_id=None):
        return list(self.stopwords)


@pytest.fixture
def fragments(monkeypatch):
    from presentation.api.routers import fragments as router
    fake = FakeFragments()
    monkeypatch.setattr(router, "_fragments", lambda request: fake)
    return fake


def _divisions(monkeypatch, fake: FakeDivisions) -> None:
    from presentation.api.routers import discovery
    monkeypatch.setattr(discovery, "_divisions", lambda request: fake)


client = TestClient(app)


def test_division_filter_needs_exactly_one_book(fragments) -> None:
    response = client.get("/fragments", params={"division": "2.2"})
    assert response.status_code == 422
    assert response.json()["detail"] == "division needs exactly one book"
    response = client.get("/fragments", params=[("book", 1), ("book", 2),
                                                 ("division", "2.2")])
    assert response.status_code == 422
    assert fragments.pages == []


def test_division_filter_reaches_the_repository(fragments) -> None:
    body = client.get("/fragments", params={"book": 57628, "division": "2.2.24"}).json()
    assert fragments.pages == [{"books": [57628], "division": "2.2.24"}]
    assert [item["indexable"] for item in body["items"]] == [True, False]
    plain = client.get("/fragments", params={"book": 57628}).json()
    assert fragments.pages[-1]["division"] is None
    assert all("indexable" in item for item in plain["items"])


def test_unknown_division_is_404(fragments) -> None:
    response = client.get("/fragments", params={"book": 57628, "division": "9.9"})
    assert response.status_code == 404
    assert response.json()["detail"] == "no division '9.9' in book 57628"


def test_stopword_only_query_warns(monkeypatch) -> None:
    _divisions(monkeypatch, FakeDivisions(stopwords=["english"]))
    response = client.get("/divisions/search", params={"q": "will"})
    assert response.status_code == 200
    body = response.json()
    assert body["divisions"] == []
    assert "english" in body["warnings"][0] and "stopwords" in body["warnings"][0]


def test_ordinary_query_has_no_warning(monkeypatch) -> None:
    _divisions(monkeypatch, FakeDivisions(rows=[{"book_id": 57634, "path": "2.9",
                                                  "title": "THE OBSTRUCTED WILL",
                                                  "book_title": "Psychology",
                                                  "rank": 0.6}]))
    body = client.get("/divisions/search", params={"q": "obstructed will"}).json()
    assert body["warnings"] == []
    assert body["divisions"][0]["path"] == "2.9"
