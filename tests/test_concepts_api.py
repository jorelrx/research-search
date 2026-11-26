"""Concept routes with a fake reader and a fake `SearchConcepts` injected
through `app.state`: search, the redirect of a merged id, and no Neo4j
anywhere on the read path."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from neo4j.exceptions import ServiceUnavailable

from domain.annotation.anchor import concept_key
from domain.annotation.concept_search import EmptyConceptQuery
from presentation.api.main import app

CANON = {"id": 7, "label_en": "Duration", "label_pt": "duração",
         "aliases": ["procrastinação", "real duration"], "books": 3, "claims": 12}


class FakeReader:
    """Keys as `concept_key` writes them; 9 was merged into 7."""

    def canonical(self, concept_id):
        return {7: 7, 9: 7}.get(concept_id)

    def concept(self, concept_id):
        return CANON

    def positions(self, concept_id, limit=100):
        return [{"author": "Zeno", "book_id": 56852, "title": "Time and Free Will",
                 "claims": [{"id": 1, "path": "1.p1", "text_pt": "t",
                             "stance": "reports", "speaker": "quoted",
                             "speaker_name": "Zeno", "quote": "q q q"}]}]

    def debate(self, concept_id, limit=50):
        side = {"id": 1, "path": "1.p1", "text_pt": "t", "stance": "asserts",
                "speaker": "author", "speaker_name": "", "quote": "q q q",
                "author": "Henri Bergson", "book_id": 56852, "title": "T"}
        return [{"relation": "opposes", "a": side, "b": {**side, "id": 2},
                 "quote_a": "a a a", "quote_b": "b b b", "note_pt": "n",
                 "echo_score": 0.7}]


class FakeSearchConcepts:
    """Stands in for `SearchConcepts`: refuses a query without a letter, like
    the real one, and answers with a match and a score."""

    def __init__(self) -> None:
        self.searched: list[tuple] = []
        self.warnings: list[str] = []

    def __call__(self, q, limit):
        self.searched.append((q, limit))
        if not concept_key(q):
            raise EmptyConceptQuery(q)
        key = concept_key(q)
        if key in ("duration", "procrastinacao", "real duration"):
            match = "label" if key == "duration" else "alias"
            return [{**CANON, "match": match, "score": 1.0 if match == "label" else 0.9}],                 list(self.warnings)
        if key == "tempo vivido":
            return [{**CANON, "match": "vector", "score": 0.71}], list(self.warnings)
        return [], list(self.warnings)


@pytest.fixture
def client():
    reader = FakeReader()
    search = FakeSearchConcepts()
    previous = getattr(app.state, "container", None)
    app.state.container = SimpleNamespace(concepts=reader, search_concepts=search)
    client = TestClient(app)
    client.reader = reader
    client.search = search
    yield client
    app.state.container = previous


def test_search_matches_alias_and_merged_label(client) -> None:
    for q in ("procrastinação", "Real-Duration"):
        body = client.get("/concepts/search", params={"q": q}).json()
        assert [c["id"] for c in body["concepts"]] == [7], q
    assert client.search.searched == [("procrastinação", 20), ("Real-Duration", 20)]


def test_search_reports_match_and_score(client) -> None:
    body = client.get("/concepts/search", params={"q": "duration", "limit": 3}).json()
    assert body["concepts"][0]["match"] == "label"
    assert body["concepts"][0]["score"] == 1.0
    assert body["concepts"][0]["aliases"] == CANON["aliases"]
    body = client.get("/concepts/search", params={"q": "tempo vivido"}).json()
    assert (body["concepts"][0]["match"], body["concepts"][0]["score"]) == ("vector", 0.71)
    assert body["warnings"] == []


def test_search_passes_warnings_through(client) -> None:
    client.search.warnings = ["concepts: vector search unavailable: refused"]
    response = client.get("/concepts/search", params={"q": "duration"})
    assert response.status_code == 200
    assert response.json()["warnings"] == ["concepts: vector search unavailable: refused"]
    assert [c["id"] for c in response.json()["concepts"]] == [7]


def test_merged_id_redirects(client) -> None:
    response = client.get("/concepts/9/positions", follow_redirects=False)
    assert response.status_code == 308
    assert response.headers["location"] == "/concepts/7/positions"
    response = client.get("/concepts/9/debate?limit=5", follow_redirects=False)
    assert response.status_code == 308
    assert response.headers["location"] == "/concepts/7/debate?limit=5"
    assert client.get("/concepts/404/positions").status_code == 404


def test_positions_and_debate_shapes(client) -> None:
    positions = client.get("/concepts/7/positions").json()
    assert positions["concept"]["id"] == 7
    assert positions["positions"][0]["author"] == "Zeno"
    debate = client.get("/concepts/7/debate").json()
    assert debate["relations"][0]["b"]["id"] == 2


def test_concept_routes_do_not_touch_neo4j(client, monkeypatch) -> None:
    from infrastructure.persistence.neo4j import driver as neo4j_driver

    def down():
        raise ServiceUnavailable("neo4j is down")

    monkeypatch.setattr(neo4j_driver, "driver", down)
    assert client.get("/concepts/search?q=duration").status_code == 200
    assert client.get("/concepts/7/positions").status_code == 200
    assert client.get("/concepts/7/debate").status_code == 200


def test_reader_does_not_import_neo4j() -> None:
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / "src/infrastructure/persistence"
              / "postgres/repositories/concept_reader.py").read_text(encoding="utf-8")
    assert "neo4j" not in source


def test_empty_query_is_422(client) -> None:
    assert client.get("/concepts/search?q=").status_code == 422
    response = client.get("/concepts/search", params={"q": "?!"})
    assert response.status_code == 422
    assert response.json()["detail"] == "q has no letter or digit to search for"
    assert client.search.searched == [("?!", 20)]
    assert client.get("/concepts/search?q=---").status_code == 422
    assert client.get("/concepts/search").status_code == 422
