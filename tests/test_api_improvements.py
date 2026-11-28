"""The improvement routes over a fake store, through the real ProposeImprovements."""
from __future__ import annotations

import dataclasses
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from application.growth.propose import ProposeImprovements
from domain.growth.improvements import Improvement
from presentation.api.main import app

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)


def _imp(id_: int, status: str = "open") -> Improvement:
    return Improvement(kind="retrieval", title=f"Lacuna {id_} sem saída", evidence={"source": "stuck_gap"},
                       gap_id=id_, status=status, id=id_, created_at=NOW, updated_at=NOW)


class FakeStore:
    def __init__(self, rows):
        self.rows = {r.id: r for r in rows}
        self.decided: list[tuple] = []

    def list(self, status, limit):
        return [r for r in self.rows.values() if status is None or r.status == status][:limit]

    def get(self, improvement_id):
        return self.rows.get(improvement_id)

    def decide(self, improvement_id, status, note):
        self.decided.append((improvement_id, status, note))
        row = self.rows.get(improvement_id)
        if row is None:
            return None
        changes = {k: v for k, v in (("status", status), ("note", note)) if v is not None}
        self.rows[improvement_id] = dataclasses.replace(row, **changes)
        return self.rows[improvement_id]


class FakeMirror:
    def __init__(self, fails: bool = False):
        self.fails = fails
        self.written: list[Improvement] = []

    def write(self, imp):
        if self.fails:
            raise PermissionError("read-only")
        self.written.append(imp)


def _client(mirror):
    store = FakeStore([_imp(1), _imp(2), _imp(3, "accepted")])
    propose = ProposeImprovements(gaps=None, books=None, store=store, mirror=mirror)
    app.state.container = SimpleNamespace(improvements=store, propose_improvements=propose)
    return TestClient(app), store, mirror


@pytest.fixture
def client():
    saved = dict(app.state._state)
    yield _client(FakeMirror())
    app.state._state.clear()
    app.state._state.update(saved)


@pytest.fixture
def broken_mirror_client():
    saved = dict(app.state._state)
    yield _client(FakeMirror(fails=True))
    app.state._state.clear()
    app.state._state.update(saved)


def test_the_list_filters_by_status(client):
    http, *_ = client
    body = http.get("/improvements", params={"status": "open"}).json()
    assert [i["id"] for i in body["improvements"]] == [1, 2]
    assert all(i["file"].endswith(".md") and "/" not in i["file"] for i in body["improvements"])
    assert body["improvements"][0]["evidence"] == {"source": "stuck_gap"}


def test_an_unknown_status_filter_is_422(client):
    http, *_ = client
    response = http.get("/improvements", params={"status": "merged"})
    assert response.status_code == 422
    assert "status must be one of" in response.json()["detail"][0]


def test_the_limit_is_bounded(client):
    http, *_ = client
    assert http.get("/improvements", params={"limit": 0}).status_code == 422
    assert http.get("/improvements", params={"limit": 501}).status_code == 422


def test_one_improvement_or_404(client):
    http, *_ = client
    assert http.get("/improvements/2").json()["id"] == 2
    missing = http.get("/improvements/99")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "improvement 99 not found"


def test_ids_outside_the_column_range_are_422(client):
    http, store, _ = client
    for bad in ("0", "-1", str(2**63)):
        assert http.get(f"/improvements/{bad}").status_code == 422
        assert http.patch(f"/improvements/{bad}", json={"note": "x"}).status_code == 422
    assert store.decided == []


def test_patch_changes_status_and_note(client):
    http, store, mirror = client
    response = http.patch("/improvements/1", json={"status": "accepted", "note": "aplicar"})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "accepted" and body["note"] == "aplicar"
    assert store.rows[1].status == "accepted"
    assert [m.id for m in mirror.written] == [1]


def test_patch_without_fields_or_with_a_bad_status_is_422(client):
    http, store, _ = client
    empty = http.patch("/improvements/1", json={})
    assert empty.status_code == 422
    assert empty.json()["detail"] == ["nothing to change: send status or note"]
    bad = http.patch("/improvements/1", json={"status": "merged"})
    assert bad.status_code == 422
    assert "status must be one of" in bad.json()["detail"][0]
    assert store.decided == []


def test_patch_of_an_unknown_id_is_404(client):
    http, *_ = client
    response = http.patch("/improvements/99", json={"note": "x"})
    assert response.status_code == 404
    assert response.json()["detail"] == "improvement 99 not found"


def test_patch_succeeds_when_the_mirror_fails(broken_mirror_client):
    http, store, _ = broken_mirror_client
    response = http.patch("/improvements/2", json={"status": "accepted"})
    assert response.status_code == 200
    assert store.rows[2].status == "accepted"
