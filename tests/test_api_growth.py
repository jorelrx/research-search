"""The growth routes over a fake container: settings, a manual run, gaps."""
from __future__ import annotations

import dataclasses
import logging
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from domain.growth.diary import GrowthEvent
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
        self.reopened: list[int] = []

    def list(self, state, limit):
        self.listed.append((state, limit))
        return [g for g in self.gaps.values() if state is None or g["state"] == state]

    def get(self, gap_id):
        return self.gaps.get(gap_id)

    def reopen(self, gap_id):
        self.reopened.append(gap_id)
        found = self.gaps.get(gap_id)
        if found is None or found["state"] not in ("stuck", "closed"):
            return False
        found["state"] = "open"
        return True


class FakeRequestBook:
    def __init__(self, fails: bool = False):
        self.fails = fails
        self.seen: list[str] = []

    def __call__(self, description):
        self.seen.append(description)
        if self.fails:
            raise RuntimeError("request not recorded")
        return 7


class FakeJobs:
    def __init__(self):
        self.enqueued: list[tuple] = []

    def enqueue(self, kind, book_id, params):
        self.enqueued.append((kind, book_id, params))
        return "abc"


GAP = {"id": 3, "state": "open", "label": "what is courage", "size": 2,
       "created_at": "2026-11-28T03:00:00+00:00", "updated_at": "2026-11-28T03:00:00+00:00",
       "origin": "demand", "diagnosis": None, "book_attempts": 0}


class FakeDiary:
    def __init__(self):
        self.written: list[tuple] = []

    def write(self, cycle_id, events, *args):
        self.written.append((cycle_id, events))
        return len(events)


class FakeRuns:
    def __init__(self):
        self.listed: list[int] = []
        self.runs = {"j2": {"job_id": "j2", "state": "completed",
                            "created_at": "2026-11-28T03:00:00+00:00", "started_at": None,
                            "finished_at": None, "cycle": 2, "note": None, "budget": None,
                            "event_count": 1, "error": ""}}

    def list(self, limit):
        self.listed.append(limit)
        return list(self.runs.values())

    def get(self, job_id):
        found = self.runs.get(job_id)
        if found is None:
            return None
        return {**found, "result": None,
                "events": [{"id": 1, "ts": "2026-11-28T03:00:01+00:00", "kind": "gap_opened",
                            "gap_id": 4, "book_id": None, "data": {}}],
                "llm_calls": {"judge": 2},
                "books": [{"book_id": 11, "origin": "demand", "gap_id": 4, "attempt_id": 1,
                           "attempt_state": "pending", "mind_phase": None}]}

    def gap_events(self, gap_id):
        return [{"id": 9, "ts": "2026-11-28T03:00:01+00:00", "kind": "gap_reopened",
                 "gap_id": gap_id, "book_id": None, "data": {"by": "api"}}]


@pytest.fixture
def client():
    saved = dict(app.state._state)
    settings, gaps, jobs = FakeSettings(), FakeGaps([GAP]), FakeJobs()
    app.state.container = SimpleNamespace(growth_settings=settings, gaps=gaps,
                                          request_book=FakeRequestBook(),
                                          growth_diary=FakeDiary(), growth_runs=FakeRuns())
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


def test_patch_persists_the_tune_settings_and_rejects_out_of_range(client):
    http, settings, *_ = client
    ok = http.patch("/growth/settings", json={"tune_min_net_wins": 5, "tune_judge_calls": 0})
    assert ok.status_code == 200
    assert (ok.json()["tune_min_net_wins"], ok.json()["tune_judge_calls"]) == (5, 0)
    assert settings.updates == [{"tune_min_net_wins": 5, "tune_judge_calls": 0}]
    bad = http.patch("/growth/settings", json={"tune_min_net_wins": 0, "tune_judge_calls": 101})
    assert bad.status_code == 422 and len(bad.json()["detail"]) == 2
    assert len(settings.updates) == 1


def test_patch_persists_the_mind_time_box_and_rejects_out_of_range(client):
    http, settings, *_ = client
    ok = http.patch("/growth/settings", json={"mind_max_minutes": 0})
    assert ok.status_code == 200 and ok.json()["mind_max_minutes"] == 0
    assert settings.updates == [{"mind_max_minutes": 0}]
    bad = http.patch("/growth/settings", json={"mind_max_minutes": 1441})
    assert bad.status_code == 422 and len(bad.json()["detail"]) == 1
    assert len(settings.updates) == 1


def test_patch_persists_the_analysis_budget_and_rejects_out_of_range(client):
    http, settings, *_ = client
    ok = http.patch("/growth/settings", json={"analysis_llm_calls": 0})
    assert ok.status_code == 200 and ok.json()["analysis_llm_calls"] == 0
    assert settings.updates == [{"analysis_llm_calls": 0}]
    bad = http.patch("/growth/settings", json={"analysis_llm_calls": 1001})
    assert bad.status_code == 422 and len(bad.json()["detail"]) == 1
    assert len(settings.updates) == 1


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


def test_a_request_is_201_with_its_gap(client):
    http, *_ = client
    response = http.post("/growth/requests", json={"description": "livros sobre marés"})
    assert response.status_code == 201
    assert response.json() == {"gap_id": 7, "job_id": None}
    assert app.state.container.request_book.seen == ["livros sobre marés"]


def test_run_now_enqueues_a_cycle(client):
    http, _s, _g, jobs = client
    response = http.post("/growth/requests",
                         json={"description": "livros sobre marés", "run_now": True})
    assert response.status_code == 201
    assert response.json() == {"gap_id": 7, "job_id": "abc"}
    assert jobs.enqueued == [("growth_cycle", None, {"manual": True, "request": 7})]


def test_a_request_without_letters_is_422(client):
    http, *_ = client
    response = http.post("/growth/requests", json={"description": "???"})
    assert response.status_code == 422
    assert app.state.container.request_book.seen == []


def test_a_request_that_was_not_recorded_is_503(client):
    http, *_ = client
    app.state.container.request_book = FakeRequestBook(fails=True)
    response = http.post("/growth/requests", json={"description": "livros sobre marés"})
    assert response.status_code == 503
    assert response.json() == {"detail": "request not recorded"}


def test_reopen_an_open_gap_is_409(client):
    http, *_ = client
    response = http.post("/growth/gaps/3/reopen")
    assert response.status_code == 409
    assert response.json()["detail"] == (
        "gap 3 is open, only stuck or closed gaps reopen")


def test_reopen_a_missing_gap_is_404(client):
    http, _s, gaps, _j = client
    assert http.post("/growth/gaps/99/reopen").status_code == 404
    assert gaps.reopened == []


def test_reopen_a_stuck_gap_returns_it(client):
    http, _s, gaps, _j = client
    gaps.gaps[3] = {**GAP, "state": "stuck", "evidence": {"x": 1}, "questions": [],
                    "attempts": [{"id": 1, "book_id": None, "origin": "demand",
                                  "state": "failed", "reason": "r", "outcome": None,
                                  "served": None, "total": None, "error": "e",
                                  "created_at": "2026-11-28T03:00:00+00:00"}]}
    response = http.post("/growth/gaps/3/reopen")
    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "open" and gaps.reopened == [3]
    assert body["evidence"] == {"x": 1} and body["attempts"][0]["state"] == "failed"


def test_get_runs_lists_them(client):
    http, *_ = client
    response = http.get("/growth/runs", params={"limit": 5})
    assert response.status_code == 200
    body = response.json()
    assert [r["job_id"] for r in body["runs"]] == ["j2"]
    assert body["runs"][0]["event_count"] == 1 and body["runs"][0]["cycle"] == 2
    assert app.state.container.growth_runs.listed == [5]
    assert http.get("/growth/runs").status_code == 200
    assert app.state.container.growth_runs.listed[-1] == 20


def test_runs_limit_is_bounded(client):
    http, *_ = client
    assert http.get("/growth/runs", params={"limit": 0}).status_code == 422
    assert http.get("/growth/runs", params={"limit": 201}).status_code == 422


def test_get_one_run_or_404(client):
    http, *_ = client
    body = http.get("/growth/runs/j2").json()
    assert body["events"][0]["kind"] == "gap_opened"
    assert body["llm_calls"] == {"judge": 2} and body["result"] is None
    assert body["books"][0]["mind_phase"] is None
    missing = http.get("/growth/runs/nope")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "growth run 'nope' not found"}


def test_reopening_a_gap_writes_the_diary(client):
    http, _s, gaps, _j = client
    gaps.gaps[3] = {**GAP, "state": "stuck", "questions": [], "attempts": []}
    assert http.post("/growth/gaps/3/reopen").status_code == 200
    assert app.state.container.growth_diary.written == [
        ("", [GrowthEvent("gap_reopened", gap_id=3, data={"by": "api"})])]


def test_a_refused_reopen_writes_nothing(client):
    http, *_ = client
    assert http.post("/growth/gaps/3/reopen").status_code == 409
    assert app.state.container.growth_diary.written == []


def test_a_gap_detail_includes_its_diary_events(client):
    http, _s, gaps, _j = client
    gaps.gaps[3] = {**GAP, "questions": []}
    body = http.get("/growth/gaps/3").json()
    assert [(e["kind"], e["gap_id"]) for e in body["events"]] == [("gap_reopened", 3)]


class BrokenRuns(FakeRuns):
    def gap_events(self, gap_id):
        raise RuntimeError("postgres went away")


def test_a_reopen_whose_diary_read_fails_still_answers_with_no_events(client, caplog):
    """The reopen is already committed: an unreadable diary never makes it 500."""
    http, _s, gaps, _j = client
    app.state.container.growth_runs = BrokenRuns()
    gaps.gaps[3] = {**GAP, "state": "stuck", "questions": [], "attempts": []}
    with caplog.at_level(logging.WARNING):
        response = http.post("/growth/gaps/3/reopen")
    assert response.status_code == 200
    assert response.json()["events"] == [] and gaps.reopened == [3]
    assert "postgres went away" in caplog.text


def test_a_gap_detail_whose_diary_read_fails_has_no_events(client):
    http, _s, gaps, _j = client
    app.state.container.growth_runs = BrokenRuns()
    gaps.gaps[3] = {**GAP, "questions": []}
    response = http.get("/growth/gaps/3")
    assert response.status_code == 200 and response.json()["events"] == []


def test_gap_ids_beyond_the_column_are_422(client):
    http, *_ = client
    assert http.get(f"/growth/gaps/{2**63}").status_code == 422
    assert http.post(f"/growth/gaps/{2**63}/reopen").status_code == 422


def test_a_gap_carries_origin_diagnosis_and_attempts(client):
    http, *_ = client
    gap = http.get("/growth/gaps").json()["gaps"][0]
    assert (gap["origin"], gap["diagnosis"], gap["book_attempts"]) == ("demand", None, 0)


def test_patch_rejects_an_unknown_librarian_provider(client):
    http, settings, *_ = client
    response = http.patch("/growth/settings", json={"librarian_provider": "gpt"})
    assert response.status_code == 422 and settings.updates == []


def test_settings_carry_the_daily_limit(client):
    http, *_ = client
    assert http.get("/growth/settings").json()["daily_limit"] == 1
