"""`POST /books/{id}/ingest`'s job record must not blur skip into ingested.

`IngestBook.__call__` returns `"skipped": True` for a book already complete
under matching versions. Before this test existed, the CLI's own `ingest`
command counted that same call as `ok += 1`, so a run that printed `book 1656
already ingested · skipped` also printed `balance: 1 ingested · 0 failed` in
the same breath — the two lines contradicted each other and undid the signal
the whole resume/skip feature exists to send.

The command is gone; the signal now has to survive being carried through a
job instead of a printed line — a caller polling `GET /jobs/{id}` reads
`result["skipped"]` to tell a no-op resume from real work.
"""
from __future__ import annotations

import threading

from fastapi.testclient import TestClient

from domain.jobs.job import Job, JobState
from presentation.api.handlers import build_handlers
from presentation.api.main import app
from presentation.api.registry import JobRegistry
from presentation.api.routers import ingestion
from presentation.api.worker import JobWorker


class _FakeIngestBook:
    """Stands in for the real `IngestBook` use case: only `__call__` is
    exercised by the ingest handler `build_handlers` returns."""

    def __init__(self, results: dict) -> None:
        self._results = results
        self.progress = None

    def __call__(self, book_id: int, reingest: bool = False) -> dict:
        result = self._results[book_id]
        if isinstance(result, Exception):
            raise result
        return result


class _FakeContainer:
    """Stands in for `presentation.container.Container`: only `ingest_book`
    is exercised by the worker's ingest handler."""

    def __init__(self, results: dict) -> None:
        self.ingest_book = _FakeIngestBook(results)


class _FakeJobStore:
    """An in-memory stand-in for `JobRepository` — enough of `JobStore` for
    `POST /books/{id}/ingest` to enqueue and `JobWorker.run_once` to run the
    job, with no Postgres involved."""

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._n = 0

    def enqueue(self, kind: str, book_id: int | None, params: dict) -> str:
        self._n += 1
        job_id = f"j{self._n}"
        self._jobs[job_id] = Job(id=job_id, kind=kind, state=JobState.QUEUED,
                                  book_id=book_id, params=params)
        return job_id

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def claim_next(self) -> Job | None:
        for job in self._jobs.values():
            if job.state == JobState.QUEUED:
                job.state = JobState.RUNNING
                return job
        return None

    def update(self, job_id: str, **fields) -> None:
        pass

    def finish(self, job_id: str, state: str, result: dict | None = None,
               error: str = "") -> None:
        job = self._jobs[job_id]
        job.state = state
        job.result = result
        job.error = error

    def cancel_requested(self, job_id: str) -> bool:
        return False


def _skipped(book_id: int) -> dict:
    return {"book_id": book_id, "title": "", "fragments": 0, "vectors": 0,
            "skipped": True}


def _ingested(book_id: int, title: str = "Apology") -> dict:
    return {"book_id": book_id, "title": title, "fragments": 3, "vectors": 12,
            "skipped": False}


def _ingest(monkeypatch, store: _FakeJobStore, book_id: int):
    monkeypatch.setattr(ingestion, "_store", lambda request: store)
    client = TestClient(app)
    return client.post(f"/books/{book_id}/ingest", json={"reingest": False})


def _run_one(store: _FakeJobStore, results: dict) -> None:
    handlers = build_handlers(_FakeContainer(results), threading.Lock())
    worker = JobWorker(store, JobRegistry(), handlers)
    assert worker.run_once()


def test_a_skipped_book_is_not_reported_as_ingested(monkeypatch) -> None:
    store = _FakeJobStore()
    response = _ingest(monkeypatch, store, 1656)
    assert response.status_code == 202
    job_id = response.json()["job_id"]

    _run_one(store, {1656: _skipped(1656)})

    job = store.get(job_id)
    assert job.state == JobState.COMPLETED
    assert job.result["skipped"] is True


def test_a_fresh_ingest_is_reported_as_ingested_not_skipped(monkeypatch) -> None:
    store = _FakeJobStore()
    response = _ingest(monkeypatch, store, 1656)
    job_id = response.json()["job_id"]

    _run_one(store, {1656: _ingested(1656)})

    job = store.get(job_id)
    assert job.state == JobState.COMPLETED
    assert job.result["skipped"] is False
    assert job.result["title"] == "Apology"


def test_ingested_skipped_and_failed_are_each_reported_on_their_own_job(
        monkeypatch) -> None:
    store = _FakeJobStore()
    skipped_job = _ingest(monkeypatch, store, 1656).json()["job_id"]
    ingested_job = _ingest(monkeypatch, store, 11).json()["job_id"]
    failed_job = _ingest(monkeypatch, store, 22622).json()["job_id"]

    results = {
        1656: _skipped(1656),
        11: _ingested(11, "Alice's Adventures in Wonderland"),
        22622: RuntimeError("boom"),
    }
    for _ in range(3):
        _run_one(store, results)

    skipped = store.get(skipped_job)
    assert skipped.state == JobState.COMPLETED
    assert skipped.result["skipped"] is True

    ingested = store.get(ingested_job)
    assert ingested.state == JobState.COMPLETED
    assert ingested.result["skipped"] is False

    failed = store.get(failed_job)
    assert failed.state == JobState.FAILED
    assert "boom" in failed.error
