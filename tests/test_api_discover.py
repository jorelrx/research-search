"""Discovery reaches Gutendex; parse reaches Project Gutenberg. Neither writes."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from presentation.api.main import app
from shared.exceptions import SourceNotFound


class FakeDiscover:
    def __init__(self) -> None:
        self.refresh = None

    def __call__(self, term, refresh=False):
        self.refresh = refresh
        return {
            "results": [{"id": 2680, "title": "Meditations",
                         "authors": ["Marcus Aurelius"], "languages": ["en"],
                         "subjects": ["Ethics"], "download_count": 12000,
                         "ingested": False}],
            "fronts": {"search": {"count": 1287, "next": "https://x/?page=2"},
                       "topic": {"count": 8, "next": None}},
        }


class FakeParse:
    def __call__(self, book_id):
        structure = type("S", (), {
            "id": book_id, "title": "Meditations",
            "divisions": [], "diagnostics": type("D", (), {
                "strategy": "headings", "confidence": 0.91,
                "text_coverage": 0.97, "warnings": ["toc: 2 titles corrected"],
            })(),
        })()
        return structure


class FakeBooks:
    """Nothing ingested — the default, so existing assertions of
    `ingested is False` stay meaningful without touching a real database."""
    def all_ids(self):
        return []


@pytest.fixture
def client(monkeypatch):
    from presentation.api.routers import gutendex
    monkeypatch.setattr(gutendex, "_discover", lambda request: FakeDiscover())
    monkeypatch.setattr(gutendex, "_parse", lambda request: FakeParse())
    monkeypatch.setattr(gutendex, "_tree_of", lambda structure: [])
    monkeypatch.setattr(gutendex, "_books", lambda request: FakeBooks())
    return TestClient(app)


def test_discover_returns_candidates(client) -> None:
    body = client.get("/discover", params={"q": "stoicism"}).json()
    assert body["candidates"][0]["id"] == 2680
    assert body["candidates"][0]["ingested"] is False


def test_discover_reports_how_much_each_front_has(client) -> None:
    """The replacement for the `limit` this endpoint used to take: instead of
    capping the list, it says what Gutendex holds and where the next page is."""
    body = client.get("/discover", params={"q": "stoicism"}).json()

    assert body["fronts"]["search"] == {"count": 1287, "next": "https://x/?page=2"}
    assert body["fronts"]["topic"] == {"count": 8, "next": None}


def test_discover_needs_a_term(client) -> None:
    assert client.get("/discover").status_code == 422


def test_parse_reports_coverage_and_warnings_without_writing(client) -> None:
    body = client.get("/books/2680/parse").json()
    assert body["coverage"] == pytest.approx(0.97)
    assert body["strategy"] == "headings"
    assert body["warnings"] == ["toc: 2 titles corrected"]


def test_a_book_gutenberg_does_not_have_is_404(client, monkeypatch) -> None:
    from presentation.api.routers import gutendex

    class Missing:
        def __call__(self, book_id):
            raise SourceNotFound(f"no book {book_id}")

    monkeypatch.setattr(gutendex, "_parse", lambda request: Missing())
    assert client.get("/books/999999/parse").status_code == 404


def test_discover_reports_real_ingestion_status(client, monkeypatch) -> None:
    """`ingested` must come from the acervo's own catalogue, not from a key
    Gutendex never sends — a candidate already in the acervo reports `True`,
    one that isn't reports `False`, both from the same response."""
    from presentation.api.routers import gutendex

    class TwoCandidates:
        def __call__(self, term, refresh=False):
            return {"results": [{"id": 2680, "title": "Meditations"},
                                {"id": 1656, "title": "Mother Night"}],
                    "fronts": {}}

    class OneIngested:
        def get(self, book_id):
            return object() if book_id == 2680 else None

        def all_ids(self):
            return [2680]

    monkeypatch.setattr(gutendex, "_discover", lambda request: TwoCandidates())
    monkeypatch.setattr(gutendex, "_books", lambda request: OneIngested())

    body = client.get("/discover", params={"q": "stoicism"}).json()
    by_id = {c["id"]: c["ingested"] for c in body["candidates"]}
    assert by_id == {2680: True, 1656: False}


def test_discover_serves_the_cached_answer_by_default(monkeypatch) -> None:
    """The Gutendex list endpoint is slow; a repeated term must not re-ask it."""
    from presentation.api.routers import gutendex

    discover = FakeDiscover()
    monkeypatch.setattr(gutendex, "_discover", lambda request: discover)
    monkeypatch.setattr(gutendex, "_books", lambda request: FakeBooks())

    TestClient(app).get("/discover", params={"q": "stoicism"})

    assert discover.refresh is False


def test_discover_refresh_asks_gutendex_again(monkeypatch) -> None:
    from presentation.api.routers import gutendex

    discover = FakeDiscover()
    monkeypatch.setattr(gutendex, "_discover", lambda request: discover)
    monkeypatch.setattr(gutendex, "_books", lambda request: FakeBooks())

    TestClient(app).get("/discover", params={"q": "stoicism", "refresh": "true"})

    assert discover.refresh is True
