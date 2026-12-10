"""The gap-analysis routes and the book process route, over fakes."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from domain.jobs.job import Job, JobKind, JobState
from presentation.api.main import app

T0 = datetime(2026, 12, 10, 3, 0, tzinfo=timezone.utc)


def _row(question, path, rank, **extra):
    return {"question": question, "question_norm": question.lower().rstrip("?"),
            "path": path, "rank": rank, "unknown": rank == "unknown",
            "unavailable": False, "deep_rank": None, "empty": False, "took_ms": 12,
            "top": [[11, "1.p1"]], "causes": [], **extra}


def _analysis(id_, gap_id, stage, rows):
    return {"id": id_, "job_id": "j9", "gap_id": gap_id, "stage": stage,
            "fingerprint": "f", "config_version": 3, "books": [[11, "pending"]],
            "summary": {"served_by": ["dense"]}, "created_at": T0, "rows": rows}


class FakeAnalyses:
    def __init__(self, analyses):
        self.analyses = analyses
        self.limits: list[int] = []

    def latest(self, gap_ids=None):
        newest = {}
        for a in sorted(self.analyses, key=lambda a: a["id"]):
            if gap_ids is None or a["gap_id"] in gap_ids:
                newest[(a["gap_id"], a["stage"])] = a
        return sorted(newest.values(), key=lambda a: a["id"])

    def for_gap(self, gap_id, limit=20):
        self.limits.append(limit)
        found = [a for a in self.analyses if a["gap_id"] == gap_id]
        return sorted(found, key=lambda a: -a["id"])[:limit]

    def for_book(self, book_id):
        return [a for a in self.analyses if any(b[0] == book_id for b in a["books"])]


class FakeGaps:
    def __init__(self, states):
        self.states = states

    def get(self, gap_id):
        return {"id": gap_id, "state": self.states[gap_id]} if gap_id in self.states else None


class FakeJobs:
    def __init__(self, jobs=()):
        self.jobs = list(jobs)
        self.enqueued: list[tuple] = []

    def list_jobs(self, limit=50, *, state=None, kind=None, book_id=None):
        return [j for j in self.jobs
                if (state is None or j.state == state) and (kind is None or j.kind == kind)
                and (book_id is None or j.book_id == book_id)][:limit]

    def enqueue(self, kind, book_id, params):
        self.enqueued.append((kind, book_id, params))
        return "new1"


@pytest.fixture
def client():
    saved = dict(app.state._state)
    analyses = FakeAnalyses([
        _analysis(1, 3, "baseline", [_row("What is courage?", "dense", 2),
                                     _row("What is courage?", "claim", None),
                                     _row("Is fear good?", "dense", "unknown")]),
        _analysis(2, 3, "after_mind", [_row("What is courage?", "claim", 1)]),
        _analysis(3, 4, "baseline", [_row("Closed one?", "dense", 1)]),
        _analysis(4, 5, "baseline", [_row("Nobody?", "dense", None)]),
    ])
    container = SimpleNamespace(
        gap_analyses=analyses, gaps=FakeGaps({3: "open", 4: "closed", 5: "stuck", 6: "open"}))
    app.state.container = container
    jobs = FakeJobs()
    app.state.jobs = jobs
    yield TestClient(app), container, jobs
    app.state._state.clear()
    app.state._state.update(saved)


def test_gap_analysis_groups_rows_into_questions_and_paths(client):
    http, *_ = client
    body = http.get("/growth/gaps/3/analysis").json()
    assert body["gap_id"] == 3
    assert set(body["latest"]) == {"baseline", "after_mind"}
    assert [a["id"] for a in body["history"]] == [2, 1]
    base = body["latest"]["baseline"]
    assert base["config_version"] == 3 and base["job_id"] == "j9"
    by_q = {q["question"]: q for q in base["questions"]}
    courage = by_q["What is courage?"]
    assert courage["question_norm"] == "what is courage"
    assert courage["paths"]["dense"]["rank"] == 2
    assert courage["paths"]["claim"]["rank"] is None
    fear = by_q["Is fear good?"]["paths"]["dense"]
    assert fear["rank"] is None and fear["unknown"] is True
    assert set(courage["paths"]["dense"]) == {
        "rank", "unknown", "unavailable", "deep_rank", "empty", "took_ms", "top", "causes"}


def test_gap_analysis_limit_bounds_the_history(client):
    http, container, _ = client
    http.get("/growth/gaps/3/analysis?limit=1")
    assert container.gap_analyses.limits == [1]
    assert http.get("/growth/gaps/3/analysis?limit=0").status_code == 422
    assert http.get("/growth/gaps/3/analysis?limit=201").status_code == 422


def test_gap_analysis_404_without_gap_and_without_analyses(client):
    http, *_ = client
    assert http.get("/growth/gaps/99/analysis").status_code == 404


def test_gap_with_no_analysis_yet_answers_empty(client):
    http, *_ = client
    body = http.get("/growth/gaps/6/analysis").json()
    assert body["latest"] == {} and body["history"] == []


def test_analyses_outlive_their_gap(client):
    http, container, _ = client
    container.gaps.states.pop(5)
    assert http.get("/growth/gaps/5/analysis").status_code == 200


def test_analysis_summary_counts_only_gaps_not_closed(client):
    http, _, jobs = client
    jobs.jobs.append(Job(id="old", kind="gap_analysis", state=JobState.COMPLETED,
                         result={"run_summary": {"gaps": 2}, "summary": {"gaps": 9}}))
    body = http.get("/growth/analysis").json()
    assert body["closed_gap_ids"] == [4]
    assert body["summary"]["gaps"] == 2            # gaps 3 and 5; 4 is closed
    assert body["summary"]["unserved"] == [5]
    assert body["last_run"] == {"job_id": "old", "state": "completed",
                                "summary": {"gaps": 2}}


def test_last_run_summary_never_falls_back_to_the_cumulative_one(client):
    http, _, jobs = client
    jobs.jobs.append(Job(id="p", kind="gap_analysis", state=JobState.QUOTA_EXHAUSTED,
                         result={"summary": {"gaps": 9}}))
    assert http.get("/growth/analysis").json()["last_run"]["summary"] is None


def test_analysis_summary_without_any_run(client):
    http, *_ = client
    assert http.get("/growth/analysis").json()["last_run"] is None


def test_analysis_run_enqueues_a_job(client):
    http, _, jobs = client
    response = http.post("/growth/analysis/run")
    assert response.status_code == 202
    assert response.json() == {"job_id": "new1", "state": "queued",
                               "events": "/jobs/new1/events"}
    assert jobs.enqueued == [(JobKind.GAP_ANALYSIS, None, {"cycle_id": ""})]


def test_analysis_run_reuses_a_queued_job(client):
    http, _, jobs = client
    jobs.jobs.append(Job(id="q1", kind="gap_analysis", state=JobState.QUEUED))
    response = http.post("/growth/analysis/run")
    assert response.status_code == 202 and response.json()["job_id"] == "q1"
    assert jobs.enqueued == []


# --- GET /books/{id}/process -------------------------------------------------

class FakeBooks:
    def get(self, book_id):
        return object() if book_id == 11 else None


class FakeProcess:
    def mind(self, book_id):
        return {"phase": "annotated", "updated_at": T0}

    def annotation(self, book_id, prompt_version, min_words):
        self.args = (book_id, prompt_version, min_words)
        return {"eligible": 10, "ok": 7, "error": 1, "pending": 2}

    def relations(self, book_id):
        return {"pairs": 5, "ok": 4, "failed": 1}


@pytest.fixture
def process_client(client, monkeypatch):
    from presentation.api.routers import books
    http, container, jobs = client
    process = FakeProcess()
    monkeypatch.setattr(books, "_books", lambda request: FakeBooks())
    monkeypatch.setattr(books, "_process", lambda request: process)
    jobs.jobs.append(Job(
        id="ing1", kind="ingest", state=JobState.COMPLETED, book_id=11,
        stages=["1/7 fetch and parse", "7/7 annotate"], stage="7/7 annotate",
        finished_at=T0))
    return http, process, jobs


def test_book_process_reports_each_part(process_client):
    http, process, _ = process_client
    body = http.get("/books/11/process").json()
    assert body["book_id"] == 11
    assert body["ingestion"] == {
        "job_id": "ing1", "state": "completed",
        "stages": ["1/7 fetch and parse", "7/7 annotate"], "stage": "7/7 annotate",
        "error": "", "finished_at": "2026-12-10T03:00:00Z"}
    assert body["mind"]["phase"] == "annotated"
    assert body["annotation"] == {"eligible": 10, "ok": 7, "error": 1, "pending": 2}
    assert body["relations"] == {"pairs": 5, "ok": 4, "failed": 1}
    assert [(a["gap_id"], a["analysis_id"], a["stage"]) for a in body["analyses"]] == [
        (3, 1, "baseline"), (3, 2, "after_mind"), (4, 3, "baseline"), (5, 4, "baseline")]
    assert process.args[0] == 11 and process.args[1] == "a3"


def test_book_process_without_ingest_or_mind(process_client):
    http, process, jobs = process_client
    jobs.jobs.clear()
    process.mind = lambda book_id: None
    body = http.get("/books/11/process").json()
    assert body["ingestion"] is None and body["mind"] is None


def test_book_process_404_for_an_unknown_book(process_client):
    http, *_ = process_client
    assert http.get("/books/12/process").status_code == 404
