"""Discovery reaches Gutendex; parse reaches Project Gutenberg. Neither writes."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from presentation.api.main import app
from shared.exceptions import SourceNotFound


class FakeDiscover:
    def __call__(self, term, limit=5):
        return [{"id": 2680, "title": "Meditations",
                 "authors": ["Marcus Aurelius"], "languages": ["en"],
                 "subjects": ["Ethics"], "download_count": 12000,
                 "ingested": False}]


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


@pytest.fixture
def client(monkeypatch):
    from presentation.api.routers import gutendex
    monkeypatch.setattr(gutendex, "_discover", lambda request: FakeDiscover())
    monkeypatch.setattr(gutendex, "_parse", lambda request: FakeParse())
    monkeypatch.setattr(gutendex, "_tree_of", lambda structure: [])
    return TestClient(app)


def test_discover_returns_candidates(client) -> None:
    body = client.get("/discover", params={"q": "stoicism"}).json()
    assert body["candidates"][0]["id"] == 2680
    assert body["candidates"][0]["ingested"] is False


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
