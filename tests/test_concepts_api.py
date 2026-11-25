"""Concept routes with a fake reader injected through `app.state`: search,
the redirect of a merged id, and no Neo4j anywhere on the read path."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from neo4j.exceptions import ServiceUnavailable

from presentation.api.main import app

CANON = {"id": 7, "label_en": "Duration", "label_pt": "duração",
         "aliases": ["procrastinação", "real duration"], "books": 3, "claims": 12}


class FakeReader:
    """Keys as `concept_key` writes them; 9 was merged into 7."""

    def __init__(self) -> None:
        self.searched: list[tuple] = []

    def search(self, key, limit=20):
        self.searched.append((key, limit))
        return [CANON] if key in ("duration", "procrastinacao", "real duration") else []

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


@pytest.fixture
def client():
    reader = FakeReader()
    previous = getattr(app.state, "container", None)
    app.state.container = SimpleNamespace(concepts=reader)
    client = TestClient(app)
    client.reader = reader
    yield client
    app.state.container = previous


def test_search_matches_alias_and_merged_label(client) -> None:
    for q in ("procrastinação", "Real-Duration"):
        body = client.get("/concepts/search", params={"q": q}).json()
        assert [c["id"] for c in body["concepts"]] == [7], q
    assert client.reader.searched == [("procrastinacao", 20), ("real duration", 20)]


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
    assert client.get("/concepts/search?q=---").status_code == 422
    assert client.get("/concepts/search").status_code == 422
