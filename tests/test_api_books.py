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
    return Book(id=2680, work_key="meditations|marcus", title="Meditations")


def _catalogue() -> dict:
    """Catalogue data for book 2680 — kept in the fake's own state, never
    passed into `Book(...)`, which no longer accepts it (spec Sec. 5)."""
    return {"shelves": ["Harvard Classics"], "subjects": ["Ethics", "Stoics"],
            "languages": ["en"], "summaries": ["A short summary."],
            "formats": {"text/html": "https://example.org/2680.html"},
            "editors": ["Some Editor"], "fragments": 184,
            "mind_phase": "annotated"}


_EMPTY_CATALOGUE = {"shelves": [], "subjects": [], "languages": [],
                    "summaries": [], "formats": {}, "editors": [], "fragments": 0}


class FakeBooks:
    def list_all(self):
        return [_book()]

    def get(self, book_id):
        return _book() if book_id == 2680 else None

    def catalogue_for(self, book_id):
        return _catalogue() if book_id == 2680 else dict(_EMPTY_CATALOGUE)

    def catalogue_for_all(self):
        return {2680: _catalogue()}


class FakeFragments:
    def for_book(self, book_id):
        return [_fragment()]

    def page(self, filters, limit, offset, division=None):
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


def test_books_report_how_many_fragments_each_holds(client) -> None:
    """Prevents: `fragments` declared on `BookSummary` and never filled, so
    every listing said `null` for a book with 184 fragments."""
    assert client.get("/books").json()["books"][0]["fragments"] == 184
    assert client.get("/books/2680").json()["fragments"] == 184


def test_books_carry_the_mind_phase(client) -> None:
    assert client.get("/books").json()["books"][0]["mind_phase"] == "annotated"
    assert client.get("/books/2680").json()["mind_phase"] == "annotated"


def test_book_detail_carries_the_catalogue(client) -> None:
    body = client.get("/books/2680").json()
    assert body["subjects"] == ["Ethics", "Stoics"]
    assert body["shelves"] == ["Harvard Classics"]
    assert body["summaries"] == ["A short summary."]
    assert body["formats"] == {"text/html": "https://example.org/2680.html"}
    assert body["editors"] == ["Some Editor"]
    assert "coverage" not in body


def test_book_detail_no_longer_reports_parser_provenance() -> None:
    from presentation.api.schemas.books import BookDetail
    fields = set(BookDetail.model_fields)
    assert not (fields & {"coverage", "parse_strategy", "confidence", "warnings"})


def test_book_detail_reports_the_catalogue() -> None:
    from presentation.api.schemas.books import BookDetail
    fields = set(BookDetail.model_fields)
    assert {"shelves", "formats", "summaries", "editors"} <= fields


def test_division_out_no_longer_reports_provenance() -> None:
    from presentation.api.schemas.books import DivisionOut
    fields = set(DivisionOut.model_fields)
    assert not (fields & {"synthetic", "confidence"})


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


def test_a_dead_dense_index_overrides_the_stage_to_corrupt(client, monkeypatch) -> None:
    """The deleted CLI listing command folded a bad dense sample into the
    printed stage as `corrupt`. `list_books`/`get_book` compute `_stage_of`
    and `_dense_of` independently and must recombine them the same way, or a
    book with a dead dense index keeps reporting `completed`."""
    from presentation.api.routers import books
    monkeypatch.setattr(books, "_dense_of", lambda book_id: "DEAD")

    body = client.get("/books").json()

    assert body["books"][0]["stage"] == "corrupt"
    assert body["books"][0]["dense"] == "DEAD"


def test_a_partial_dense_sample_overrides_the_stage_on_the_detail_route_too(
        client, monkeypatch) -> None:
    from presentation.api.routers import books
    monkeypatch.setattr(books, "_dense_of", lambda book_id: "3/64")

    body = client.get("/books/2680").json()

    assert body["stage"] == "corrupt"
    assert body["dense"] == "3/64"


@pytest.mark.parametrize("verdict", ["empty", "unknown"])
def test_an_inconclusive_dense_sample_does_not_override_the_stage(
        client, monkeypatch, verdict) -> None:
    """`empty` (nothing to sample) and `unknown` (the sample itself failed)
    are not evidence of corruption — only `DEAD` and a partial `N/M` are."""
    from presentation.api.routers import books
    monkeypatch.setattr(books, "_dense_of", lambda book_id: verdict)

    body = client.get("/books").json()

    assert body["books"][0]["stage"] == "completed"
    assert body["books"][0]["dense"] == verdict


def test_fragments_never_touches_the_embedding_model(client) -> None:
    """No `q` means no vector to produce. If this ever reaches the container's
    model, a filter-only listing has started paying for a search."""
    from presentation.api.routers import fragments
    import inspect
    source = inspect.getsource(fragments)
    assert "embedding" not in source
    assert "prepare_query" not in source


def test_fragment_claims_only_when_asked(client, monkeypatch) -> None:
    from types import SimpleNamespace
    claim = {"id": 31, "speaker": "quoted", "speaker_name": "Zeno", "stance": "reports",
             "quote": "the arrow is at rest", "text_pt": "a flecha está parada",
             "concepts": []}
    calls = []

    class FakeConcepts:
        def claims_for(self, keys):
            calls.append(list(keys))
            return {(2680, "2.1.p3"): [claim]}

    monkeypatch.setattr(app.state, "container", SimpleNamespace(concepts=FakeConcepts()),
                        raising=False)
    assert client.get("/books/2680/fragments/2.1.p3").json()["claims"] is None
    assert calls == []
    body = client.get("/books/2680/fragments/2.1.p3", params={"claims": "true"}).json()
    assert body["claims"] == [claim]
    assert calls == [[(2680, "2.1.p3")]]
    other = client.get("/books/2680/fragments/2.1.p9", params={"claims": "true"}).json()
    assert other["claims"] == []
