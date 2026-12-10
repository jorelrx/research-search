"""The job table is the queue, the history and the durable half of progress.

These run against a real Postgres: the claim uses FOR UPDATE SKIP LOCKED, and
a fake would not exercise the one line that matters.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from domain.jobs.job import JobState
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.job_repository import (
    JobRepository,
)


@pytest.fixture
def repository() -> JobRepository:
    with connect() as connection:
        connection.execute("DELETE FROM job WHERE kind = 'test'")
    return JobRepository()


def _force_state(job_id: str, state: str) -> None:
    """Move one known job, without disturbing the shared queue."""
    with connect() as connection:
        connection.execute("UPDATE job SET state = %s WHERE id = %s",
                           (state, job_id))


def test_enqueue_then_get_round_trips(repository: JobRepository) -> None:
    job_id = repository.enqueue(kind="test", book_id=2680, params={"reingest": True})
    job = repository.get(job_id)
    assert job is not None
    assert job.state == JobState.QUEUED
    assert job.book_id == 2680
    assert job.params == {"reingest": True}


def test_claim_next_takes_the_oldest_and_marks_it_running(
        repository: JobRepository) -> None:
    first = repository.enqueue(kind="test", book_id=1, params={})
    repository.enqueue(kind="test", book_id=2, params={})
    claimed = repository.claim_next()
    assert claimed is not None and claimed.id == first
    assert claimed.state == JobState.RUNNING
    assert repository.get(first).started_at is not None


def test_claim_next_returns_none_on_an_empty_queue(
        repository: JobRepository) -> None:
    assert repository.claim_next() is None


def test_finish_records_result_and_stamps_the_end(
        repository: JobRepository) -> None:
    job_id = repository.enqueue(kind="test", book_id=1, params={})
    repository.claim_next()
    repository.finish(job_id, JobState.COMPLETED, result={"vectors": 3611})
    job = repository.get(job_id)
    assert job.state == JobState.COMPLETED
    assert job.result == {"vectors": 3611}
    assert job.finished_at is not None


def test_request_cancel_only_raises_the_flag(repository: JobRepository) -> None:
    """Stopping a running job is the worker's business; the repository just
    raises the flag that `JobProgress.advance` reads."""
    job_id = repository.enqueue(kind="test", book_id=1, params={})
    repository.claim_next()
    repository.request_cancel(job_id)
    assert repository.cancel_requested(job_id) is True
    assert repository.get(job_id).state == JobState.RUNNING


def test_requeue_running_recovers_jobs_orphaned_by_a_restart(
        repository: JobRepository) -> None:
    job_id = repository.enqueue(kind="test", book_id=1, params={})
    repository.claim_next()
    assert repository.requeue_running() >= 1
    assert repository.get(job_id).state == JobState.QUEUED


def test_list_jobs_filters_by_state(repository: JobRepository) -> None:
    """SQL, not a slice of the page: a `queued` job older than `limit` rows of
    history has to come back, and it only does if the WHERE runs first.

    The state is set with an UPDATE rather than `claim_next`, which takes the
    oldest queued job *in the table* — on a live database that is somebody's
    real ingest, not the sentinel this test enqueued.
    """
    queued = repository.enqueue(kind="test", book_id=1, params={})
    running = repository.enqueue(kind="test", book_id=2, params={})
    _force_state(running, JobState.RUNNING)

    ids = {job.id for job in repository.list_jobs(state=JobState.RUNNING)}
    assert running in ids and queued not in ids
    assert all(job.state == JobState.RUNNING for job in
               repository.list_jobs(state=JobState.RUNNING))


def test_list_jobs_filters_by_kind_and_book(repository: JobRepository) -> None:
    mine = repository.enqueue(kind="test", book_id=55752, params={})
    other = repository.enqueue(kind="test", book_id=11, params={})
    ids = {job.id for job in repository.list_jobs(kind="test", book_id=55752)}
    assert mine in ids and other not in ids


def test_list_jobs_without_filters_still_returns_everything(
        repository: JobRepository) -> None:
    job_id = repository.enqueue(kind="test", book_id=1, params={})
    assert job_id in {job.id for job in repository.list_jobs()}


def _stopped(repository: JobRepository, state: str, error: str = "") -> str:
    """A job that ran and stopped, without claiming from the shared queue."""
    job_id = repository.enqueue(kind="test", book_id=2680, params={"force": False})
    _force_state(job_id, JobState.RUNNING)
    repository.finish(job_id, state, error=error)
    return job_id


def test_resume_puts_a_failed_job_back_in_the_queue(
        repository: JobRepository) -> None:
    job_id = _stopped(repository, JobState.FAILED,
                      error="Codex quota unavailable; 429")
    job = repository.resume(job_id)
    assert job is not None
    assert job.id == job_id and job.state == JobState.QUEUED
    assert job.params == {"force": False} and job.book_id == 2680
    assert job.error == "" and job.result is None
    assert job.started_at is None and job.finished_at is None
    assert job.notes[-1] == "resumed after: Codex quota unavailable; 429"


def test_resume_notes_a_failure_with_no_error_text(
        repository: JobRepository) -> None:
    job = repository.resume(_stopped(repository, JobState.FAILED))
    assert job.notes[-1] == "resumed after: (no error recorded)"


def test_resume_clears_the_cancel_flag(repository: JobRepository) -> None:
    """A job cancelled while running keeps `cancel_requested`; left up, the
    resumed run would stop again at its first fragment."""
    job_id = repository.enqueue(kind="test", book_id=2680, params={})
    _force_state(job_id, JobState.RUNNING)
    repository.request_cancel(job_id)
    repository.finish(job_id, JobState.CANCELLED, error="cancelled")
    job = repository.resume(job_id)
    assert job.cancel_requested is False
    assert repository.cancel_requested(job_id) is False
    assert job.notes[-1] == "resumed after cancel"


def test_resume_twice_queues_once(repository: JobRepository) -> None:
    job_id = _stopped(repository, JobState.FAILED, error="x")
    assert repository.resume(job_id) is not None
    assert repository.resume(job_id) is None
    notes = repository.get(job_id).notes
    assert sum(1 for note in notes if note.startswith("resumed")) == 1


def test_resume_refuses_other_states(repository: JobRepository) -> None:
    queued = repository.enqueue(kind="test", book_id=1, params={})
    assert repository.resume(queued) is None
    assert repository.get(queued).notes == []
    completed = _stopped(repository, JobState.COMPLETED)
    assert repository.resume(completed) is None
    assert repository.resume("no-such-job") is None


def test_resume_puts_a_quota_stopped_job_back_with_its_note(
        repository: JobRepository) -> None:
    """`quota_exhausted` is resumable like `failed`: same id, the partial
    result dropped, and the note says it was the quota, not an error."""
    job_id = repository.enqueue(kind="test", book_id=2680, params={"force": False})
    _force_state(job_id, JobState.RUNNING)
    repository.finish(job_id, JobState.QUOTA_EXHAUSTED, error="quota (judge)",
                      result={"cycle": 3, "quota_resets_at": ""})
    job = repository.resume(job_id)
    assert job is not None
    assert job.id == job_id and job.state == JobState.QUEUED
    assert job.error == "" and job.result is None and job.finished_at is None
    assert job.notes[-1] == "resumed after quota"
    assert repository.resume(job_id) is None
