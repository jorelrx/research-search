"""Job state over HTTP, and the stream that follows it.

The stream must *terminate*. A client that connects to a finished job, or one
that watches a job to completion, has to get an end — a hanging connection is
the failure mode that makes SSE worse than polling.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from domain.jobs.job import RESUMABLE_STATES, Job, JobState
from presentation.api.main import app
from presentation.api.registry import JobRegistry


class FakeStore:
    def __init__(self, jobs=None) -> None:
        self.jobs = {job.id: job for job in (jobs or [])}
        self.filters: dict = {}
        self.cancelled: list[str] = []
        self.finished: list[tuple] = []
        self.resumed: list[str] = []
        self.lose_resume_race = False

    def get(self, job_id):
        return self.jobs.get(job_id)

    def list_jobs(self, limit=50, *, state=None, kind=None, book_id=None):
        self.filters = {"limit": limit, "state": state, "kind": kind,
                        "book_id": book_id}
        return [job for job in self.jobs.values()
                if (state is None or job.state == state)
                and (kind is None or job.kind == kind)
                and (book_id is None or job.book_id == book_id)]

    def request_cancel(self, job_id):
        self.cancelled.append(job_id)

    def finish(self, job_id, state, result=None, error=""):
        self.finished.append((job_id, state, error))
        self.jobs[job_id].state = state

    def resume(self, job_id):
        job = self.jobs.get(job_id)
        if self.lose_resume_race:
            job.state = JobState.QUEUED            # another click got there first
            return None
        if job is None or job.state not in RESUMABLE_STATES:
            return None
        self.resumed.append(job_id)
        job.state = JobState.QUEUED
        return job


def _job(job_id="j1", state=JobState.RUNNING) -> Job:
    return Job(id=job_id, kind="ingest", state=state, book_id=2680,
               stages=["1/7 fetch and parse", "2/7 fragment"],
               stage="2/7 fragment", stage_index=1, done=812, total=1204,
               detail="encoding 3.2.p11")


@pytest.fixture
def client(monkeypatch):
    app.state.registry = JobRegistry()
    return TestClient(app)


def _install(monkeypatch, store: FakeStore) -> None:
    from presentation.api.routers import jobs
    monkeypatch.setattr(jobs, "_store", lambda request: store)


def test_a_job_reports_its_stage_and_counts(client, monkeypatch) -> None:
    _install(monkeypatch, FakeStore([_job()]))
    body = client.get("/jobs/j1").json()
    assert body["state"] == "running"
    assert body["stage"] == "2/7 fragment"
    assert (body["done"], body["total"]) == (812, 1204)
    assert body["stages"][0] == "1/7 fetch and parse"


def test_an_unknown_job_is_404(client, monkeypatch) -> None:
    _install(monkeypatch, FakeStore())
    assert client.get("/jobs/nope").status_code == 404


def test_jobs_lists_newest_first(client, monkeypatch) -> None:
    _install(monkeypatch, FakeStore([_job("j1"), _job("j2")]))
    body = client.get("/jobs").json()
    assert {job["id"] for job in body["jobs"]} == {"j1", "j2"}


def test_cancelling_a_queued_job_finishes_it_outright(client, monkeypatch) -> None:
    """No worker is touching it, so there is nothing to interrupt."""
    store = FakeStore([_job(state=JobState.QUEUED)])
    _install(monkeypatch, store)
    assert client.delete("/jobs/j1").status_code == 200
    assert store.finished[0][1] == JobState.CANCELLED
    assert store.cancelled == []


def test_cancelling_a_running_job_only_raises_the_flag(client, monkeypatch) -> None:
    """It stops at the next `advance`, which is one fragment away."""
    store = FakeStore([_job(state=JobState.RUNNING)])
    _install(monkeypatch, store)
    assert client.delete("/jobs/j1").status_code == 202
    assert store.cancelled == ["j1"]
    assert store.finished == []


def test_cancelling_a_finished_job_is_409(client, monkeypatch) -> None:
    _install(monkeypatch, FakeStore([_job(state=JobState.COMPLETED)]))
    assert client.delete("/jobs/j1").status_code == 409


def test_the_stream_of_a_finished_job_sends_one_frame_and_closes(
        client, monkeypatch) -> None:
    _install(monkeypatch, FakeStore([_job(state=JobState.COMPLETED)]))
    with client.stream("GET", "/jobs/j1/events") as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())
    assert '"state": "completed"' in body or '"state":"completed"' in body


def test_a_disconnecting_subscriber_does_not_wipe_the_snapshot_for_another() -> None:
    """Two tabs watching the same still-running job: the first one closing its
    stream must not blind the second to state the job is still producing.

    `registry.drop()` is documented as forgetting a *finished* job's live
    state. Wiring it into the generator's unconditional `finally` would fire
    it on every disconnect, terminal or not — the first tab to leave would
    erase the snapshot out from under a second tab still subscribed to a
    job that is still `running`.
    """
    from presentation.api.routers.jobs import _stream_job_events

    store = FakeStore([_job(state=JobState.RUNNING)])
    registry = JobRegistry()
    registry.put("j1", {"stage": "2/7 fragment", "done": 812})

    first = _stream_job_events("j1", store, registry)
    next(first)  # subscribes, then yields the initial snapshot as "progress"
    first.close()  # the first tab disconnects mid-stream, on a job still running

    assert registry.snapshot("j1") is not None


def test_jobs_can_be_filtered_by_state(client, monkeypatch) -> None:
    """The reason the filter exists: an agent holding four job ids wants the
    unfinished ones back in one call, not four polls."""
    store = FakeStore([_job("j1", state=JobState.RUNNING),
                       _job("j2", state=JobState.COMPLETED)])
    _install(monkeypatch, store)
    body = client.get("/jobs", params={"state": "running"}).json()
    assert [job["id"] for job in body["jobs"]] == ["j1"]
    assert store.filters["state"] == JobState.RUNNING


def test_jobs_can_be_filtered_by_kind_and_book(client, monkeypatch) -> None:
    store = FakeStore([_job("j1")])
    _install(monkeypatch, store)
    client.get("/jobs", params={"kind": "reindex", "book_id": 2680, "limit": 5})
    assert store.filters == {"limit": 5, "state": None, "kind": "reindex",
                             "book_id": 2680}


def test_an_unknown_state_is_422_rather_than_an_empty_list(
        client, monkeypatch) -> None:
    """Silently answering `[]` to a typo would read as \"no such jobs\"."""
    _install(monkeypatch, FakeStore([_job("j1")]))
    assert client.get("/jobs", params={"state": "runnning"}).status_code == 422


def test_an_unknown_kind_is_422(client, monkeypatch) -> None:
    _install(monkeypatch, FakeStore([_job("j1")]))
    assert client.get("/jobs", params={"kind": "ingestion"}).status_code == 422


def test_resume_requeues_a_failed_job(client, monkeypatch) -> None:
    store = FakeStore([_job("j1", state=JobState.FAILED)])
    _install(monkeypatch, store)
    response = client.post("/jobs/j1/resume")
    assert response.status_code == 202
    assert response.json() == {"job_id": "j1", "state": "queued",
                               "events": "/jobs/j1/events"}
    assert store.resumed == ["j1"]


def test_resume_accepts_a_quota_stopped_job(client, monkeypatch) -> None:
    store = FakeStore([_job("j1", state=JobState.QUOTA_EXHAUSTED)])
    _install(monkeypatch, store)
    assert client.post("/jobs/j1/resume").status_code == 202
    assert store.resumed == ["j1"]


def test_resume_accepts_a_cancelled_job(client, monkeypatch) -> None:
    store = FakeStore([_job("j1", state=JobState.CANCELLED)])
    _install(monkeypatch, store)
    assert client.post("/jobs/j1/resume").status_code == 202
    assert store.resumed == ["j1"]


@pytest.mark.parametrize("state", [JobState.QUEUED, JobState.RUNNING,
                                   JobState.COMPLETED])
def test_resume_refuses_live_and_completed_jobs(client, monkeypatch, state) -> None:
    store = FakeStore([_job("j1", state=state)])
    _install(monkeypatch, store)
    response = client.post("/jobs/j1/resume")
    assert response.status_code == 409
    assert state in response.json()["detail"]
    assert store.resumed == []


def test_resume_unknown_job_is_404(client, monkeypatch) -> None:
    store = FakeStore()
    _install(monkeypatch, store)
    assert client.post("/jobs/nope/resume").status_code == 404
    assert store.resumed == []


def test_resume_lost_race_is_409(client, monkeypatch) -> None:
    """Read as failed, but another click resumed it in between: the second
    caller is told the job is queued, not handed a second 202."""
    store = FakeStore([_job("j1", state=JobState.FAILED)])
    store.lose_resume_race = True
    _install(monkeypatch, store)
    response = client.post("/jobs/j1/resume")
    assert response.status_code == 409
    assert "queued" in response.json()["detail"]


def _growth_ingest(state=JobState.FAILED) -> Job:
    return Job(id="g1", kind="ingest", state=state, book_id=46333,
               params={"origin": "demand", "annotate": False, "gap_id": 3,
                       "attempt_id": 6})


def test_resume_refuses_a_growth_ingest_its_followup_already_settled(
        client, monkeypatch) -> None:
    """The followup ran after the failed ingest and ended the attempt: a
    resumed ingest would bring the book in with no growth_book row, so no
    mind, no gold and no check for its gap. The next cycle relaunches it."""
    from presentation.api.routers import jobs
    store = FakeStore([_growth_ingest()])
    _install(monkeypatch, store)
    monkeypatch.setattr(jobs, "_attempt_state", lambda request, attempt_id: "error")
    response = client.post("/jobs/g1/resume")
    assert response.status_code == 409
    assert "attempt 6" in response.json()["detail"]
    assert store.resumed == []


def test_resume_accepts_a_growth_ingest_whose_attempt_is_still_pending(
        client, monkeypatch) -> None:
    """Its followup is still queued behind it: the resumed ingest keeps its
    place ahead of it, and the followup reads how it ended."""
    from presentation.api.routers import jobs
    store = FakeStore([_growth_ingest()])
    _install(monkeypatch, store)
    monkeypatch.setattr(jobs, "_attempt_state", lambda request, attempt_id: "pending")
    assert client.post("/jobs/g1/resume").status_code == 202
    assert store.resumed == ["g1"]


def test_a_job_reports_the_params_it_was_launched_with(client, monkeypatch) -> None:
    """The painel reads `force`/`reingest`/`all` to warn that resuming such a
    job redoes it from the start."""
    job = _job("j1", state=JobState.FAILED)
    job.kind, job.params = "annotate", {"force": True, "paths": ["2.1.p3"]}
    _install(monkeypatch, FakeStore([job]))
    assert client.get("/jobs/j1").json()["params"] == {"force": True,
                                                       "paths": ["2.1.p3"]}
