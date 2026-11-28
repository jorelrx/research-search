"""The growth routes over a fake container: settings, a manual run, gaps."""
from __future__ import annotations

import dataclasses
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from domain.growth.settings import GrowthSettings
from presentation.api.main import app


class FakeSettings:
    def __init__(self, gs: GrowthSettings | None = None):
        self.gs = gs or GrowthSettings()
        self.updates: list[dict] = []

    def get(self):
        return self.gs

    def update(self, **fields):
        self.updates.append(fields)
        self.gs = dataclasses.replace(self.gs, **fields)
        return self.gs


class FakeGaps:
    def __init__(self, gaps=None):
        self.gaps = {g["id"]: g for g in (gaps or [])}
        self.listed: list[tuple] = []

    def list(self, state, limit):
        self.listed.append((state, limit))
        return [g for g in self.gaps.values() if state is None or g["state"] == state]

    def get(self, gap_id):
        return self.gaps.get(gap_id)


class FakeJobs:
    def __init__(self):
        self.enqueued: list[tuple] = []

    def enqueue(self, kind, book_id, params):
        self.enqueued.append((kind, book_id, params))
        return "abc"


GAP = {"id": 3, "state": "open", "label": "what is courage", "size": 2,
       "created_at": "2026-11-28T03:00:00+00:00", "updated_at": "2026-11-28T03:00:00+00:00"}


@pytest.fixture
def client():
    saved = dict(app.state._state)
    settings, gaps, jobs = FakeSettings(), FakeGaps([GAP]), FakeJobs()
    app.state.container = SimpleNamespace(growth_settings=settings, gaps=gaps)
    app.state.jobs = jobs
    yield TestClient(app), settings, gaps, jobs
    app.state._state.clear()
    app.state._state.update(saved)


def test_get_settings_returns_the_current_row(client):
    http, *_ = client
    body = http.get("/growth/settings").json()
    assert body == dataclasses.asdict(GrowthSettings())


def test_patch_rejects_an_unknown_provider(client):
    http, settings, *_ = client
    response = http.patch("/growth/settings", json={"judge_provider": "gpt"})
    assert response.status_code == 422
    assert any("judge_provider" in e for e in response.json()["detail"])
    assert settings.updates == []


def test_patch_rejects_a_bad_hour(client):
    http, settings, *_ = client
    response = http.patch("/growth/settings", json={"daily_at": "3:00"})
    assert response.status_code == 422 and settings.updates == []


def test_patch_merges_with_the_current_settings(client):
    http, settings, *_ = client
    settings.gs = GrowthSettings(daily_at="04:30")
    response = http.patch("/growth/settings", json={"judge_sample": 40})
    assert response.status_code == 200
    assert response.json()["judge_sample"] == 40
    assert response.json()["daily_at"] == "04:30"
    assert settings.updates == [{"judge_sample": 40}]


def test_run_enqueues_a_manual_cycle(client):
    http, _s, _g, jobs = client
    response = http.post("/growth/run")
    assert response.status_code == 202
    assert response.json() == {"job_id": "abc", "state": "queued",
                               "events": "/jobs/abc/events"}
    assert jobs.enqueued == [("growth_cycle", None, {"manual": True})]


def test_gaps_are_listed_by_state(client):
    http, _s, gaps, _j = client
    body = http.get("/growth/gaps", params={"state": "open", "limit": 10}).json()
    assert [g["id"] for g in body["gaps"]] == [3]
    assert gaps.listed == [("open", 10)]


def test_an_unknown_gap_state_is_422(client):
    http, *_ = client
    assert http.get("/growth/gaps", params={"state": "pending"}).status_code == 422


def test_a_missing_gap_is_404(client):
    http, *_ = client
    assert http.get("/growth/gaps/99").status_code == 404


def test_a_gap_comes_with_its_questions(client):
    http, _s, gaps, _j = client
    gaps.gaps[3] = {**GAP, "questions": [{
        "search_id": 7, "question": "what is courage", "origin": "api",
        "ts": "2026-11-28T02:00:00+00:00", "feedback": "useless", "judgement": None}]}
    body = http.get("/growth/gaps/3").json()
    assert body["id"] == 3 and body["questions"][0]["feedback"] == "useless"
