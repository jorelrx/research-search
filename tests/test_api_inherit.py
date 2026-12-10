"""`POST /admin/inherit`: every refusal is answered before anything is queued."""
from __future__ import annotations

import logging
from types import SimpleNamespace

import psycopg
import pytest
from fastapi.testclient import TestClient

from domain.jobs.job import JobKind
from presentation.api.main import app


class FakeJobs:
    def __init__(self) -> None:
        self.enqueued: list[tuple] = []

    def enqueue(self, kind, book_id, params):
        self.enqueued.append((kind, book_id, params))
        return "i1"


class FakeSource:
    def __init__(self, answer=True) -> None:
        self.answer = answer
        self.asked: list[str] = []

    def exists(self, version):
        self.asked.append(version)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def client(monkeypatch):
    from presentation.api.routers import ingestion
    monkeypatch.setattr(ingestion, "settings",
                        lambda: SimpleNamespace(acervo_version="0.0.98"))
    saved = dict(app.state._state)
    jobs, source = FakeJobs(), FakeSource()
    app.state.container = SimpleNamespace(inherit_source=source)
    app.state.jobs = jobs
    http = TestClient(app)
    http.jobs, http.source = jobs, source
    yield http
    app.state._state.clear()
    app.state._state.update(saved)


def test_inherit_enqueues_one_job(client):
    r = client.post("/admin/inherit", json={"from": "0.0.97"})
    assert r.status_code == 202
    assert r.json() == {"job_id": "i1", "state": "queued", "events": "/jobs/i1/events"}
    assert client.jobs.enqueued == [(JobKind.INHERIT_BOOKS, None, {"from": "0.0.97"})]
    assert client.jobs.enqueued[0][0] == "inherit_books"
    assert client.source.asked == ["0.0.97"]


def test_inherit_refuses_the_current_version(client):
    r = client.post("/admin/inherit", json={"from": "0.0.98"})
    assert r.status_code == 422
    assert r.json()["detail"] == "cannot inherit from the version this process serves"
    assert client.jobs.enqueued == [] and client.source.asked == []


def test_inherit_refuses_a_malformed_version(client):
    client.source.answer = ValueError("ACERVO_VERSION must be digits and dots: 'x;y'")
    r = client.post("/admin/inherit", json={"from": "x;y"})
    assert r.status_code == 422
    assert r.json()["detail"] == "ACERVO_VERSION must be digits and dots: 'x;y'"
    assert client.jobs.enqueued == []


def test_inherit_refuses_an_empty_or_missing_version(client):
    assert client.post("/admin/inherit", json={"from": ""}).status_code == 422
    assert client.post("/admin/inherit", json={}).status_code == 422
    assert client.post("/admin/inherit", json={"from": "1" * 33}).status_code == 422
    assert client.jobs.enqueued == [] and client.source.asked == []


def test_inherit_404_for_a_version_without_a_database(client):
    client.source.answer = False
    r = client.post("/admin/inherit", json={"from": "0.0.42"})
    assert r.status_code == 404
    assert r.json()["detail"] == "no database for acervo 0.0.42"
    assert client.jobs.enqueued == []


def test_inherit_503_when_the_source_cannot_be_read(client, caplog):
    client.source.answer = psycopg.OperationalError("connection refused")
    with caplog.at_level(logging.WARNING, logger="presentation.api.routers.ingestion"):
        r = client.post("/admin/inherit", json={"from": "0.0.97"})
    assert r.status_code == 503
    assert r.json()["detail"] == "cannot read acervo 0.0.97: connection refused"
    assert client.jobs.enqueued == []
    logged = [rec for rec in caplog.records if rec.name == "presentation.api.routers.ingestion"]
    assert logged and "0.0.97" in logged[0].getMessage()
    assert logged[0].exc_info is not None
