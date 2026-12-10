"""`search_id` on /search and `POST /search/{id}/feedback`, over a fake container."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from domain.growth.records import Feedback, SearchRecord
from presentation.api.main import app
from test_api_search import FakeSearch, _install, _passage


class FakeLog:
    def __init__(self, known=()):
        self.known = set(known)
        self.feedback = []

    def get(self, search_id):
        return (SearchRecord("q", {}, [], 1, 200, id=search_id)
                if search_id in self.known else None)

    def add_feedback(self, f):
        self.feedback.append(f)


@pytest.fixture
def client(monkeypatch):
    app.state.reranker = None
    yield TestClient(app)
    if hasattr(app.state, "container"):
        del app.state.container


def _container(record=lambda *a, **k: None, log=None):
    app.state.container = SimpleNamespace(
        record_search=record, search_log=log or FakeLog(), log_unanswered=lambda q: None)


def test_search_returns_its_search_id(client, monkeypatch) -> None:
    _install(monkeypatch, FakeSearch(passages=[_passage()]))
    _container(lambda *a, **k: 41)
    assert client.get("/search", params={"q": "x"}).json()["search_id"] == 41


def test_search_still_answers_when_the_log_fails(client, monkeypatch) -> None:
    _install(monkeypatch, FakeSearch(passages=[_passage()]))
    _container(lambda *a, **k: None)
    response = client.get("/search", params={"q": "x"})
    assert response.status_code == 200 and response.json()["search_id"] is None


def test_a_failed_search_is_recorded_with_503(client, monkeypatch) -> None:
    _install(monkeypatch, FakeSearch(warnings=["a", "b"]))
    seen = []
    _container(lambda *a, **k: seen.append(a) or 5)
    response = client.get("/search", params={"q": "x"})
    assert response.status_code == 503
    assert seen[0][4] == 503 and response.json()["search_id"] == 5


def test_feedback_on_an_unknown_search_is_404(client) -> None:
    _container(log=FakeLog())
    response = client.post("/search/9/feedback", json={"verdict": "useful"})
    assert response.status_code == 404


def test_feedback_rejects_an_unknown_verdict(client) -> None:
    _container(log=FakeLog({9}))
    assert client.post("/search/9/feedback", json={"verdict": "meh"}).status_code == 422


def test_feedback_is_stored_with_its_passages(client) -> None:
    log = FakeLog({41})
    _container(log=log)
    response = client.post("/search/41/feedback", json={
        "verdict": "partial", "reason": "x",
        "passages": [{"book_id": 11, "path": "2.1.p3"}, {"book_id": 2680, "path": "2.1.p3"}]})
    assert response.status_code == 200
    assert response.json() == {"search_id": 41, "verdict": "partial"}
    assert log.feedback == [Feedback(41, "partial", "x", ((11, "2.1.p3"), (2680, "2.1.p3")))]


def test_feedback_names_a_passage_by_book_and_path(client) -> None:
    _container(log=FakeLog({41}))
    bare = client.post("/search/41/feedback", json={"verdict": "partial", "passages": ["2.1.p3"]})
    assert bare.status_code == 422


def test_feedback_takes_at_most_fifty_passages(client) -> None:
    log = FakeLog({41})
    _container(log=log)
    many = [{"book_id": 1, "path": f"p{i}"} for i in range(51)]
    assert client.post("/search/41/feedback",
                       json={"verdict": "useless", "passages": many}).status_code == 422
    assert client.post("/search/41/feedback",
                       json={"verdict": "useless", "passages": many[:50]}).status_code == 200


def test_feedback_reason_is_at_most_2000_characters(client) -> None:
    _container(log=FakeLog({41}))
    too_long = client.post("/search/41/feedback", json={"verdict": "useless", "reason": "x" * 2001})
    assert too_long.status_code == 422
    fits = client.post("/search/41/feedback", json={"verdict": "useless", "reason": "x" * 2000})
    assert fits.status_code == 200


@pytest.mark.parametrize("search_id", [0, -1, 2**63])
def test_feedback_search_id_must_be_a_positive_bigint(client, search_id) -> None:
    log = FakeLog({search_id})
    _container(log=log)
    response = client.post(f"/search/{search_id}/feedback", json={"verdict": "useful"})
    assert response.status_code == 422
    assert log.feedback == []


def test_feedback_takes_the_largest_bigint(client) -> None:
    _container(log=FakeLog({2**63 - 1}))
    assert client.post(f"/search/{2**63 - 1}/feedback",
                       json={"verdict": "useful"}).status_code == 200


def test_the_search_records_its_config_version(client, monkeypatch) -> None:
    search = FakeSearch(passages=[_passage()])
    search.config_version = 3
    _install(monkeypatch, search)
    seen = []
    _container(lambda *a, **k: seen.append(k) or 1)
    client.get("/search", params={"q": "x"})
    assert seen[0]["config_version"] == 3


def test_an_unversioned_search_records_no_version(client, monkeypatch) -> None:
    _install(monkeypatch, FakeSearch(passages=[_passage()]))
    seen = []
    _container(lambda *a, **k: seen.append(k) or 1)
    client.get("/search", params={"q": "x"})
    assert seen[0]["config_version"] is None


def test_a_503_search_records_its_config_version(client, monkeypatch) -> None:
    search = FakeSearch(warnings=["a", "b"])
    search.config_version = 4
    _install(monkeypatch, search)
    seen = []
    _container(lambda *a, **k: seen.append((a, k)) or 1)
    assert client.get("/search", params={"q": "x"}).status_code == 503
    assert seen[0][0][4] == 503 and seen[0][1]["config_version"] == 4
