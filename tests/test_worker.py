"""One job at a time, forever. The serialisation is deliberate: worker and
search share one BGE-M3, and FlagEmbedding does not declare itself thread-safe."""
from __future__ import annotations

from domain.jobs.job import Job, JobState
from presentation.api.registry import JobRegistry
from presentation.api.worker import JobWorker
from shared.exceptions import JobCancelled


class FakeStore:
    def __init__(self, jobs: list[Job] | None = None) -> None:
        self.queue = list(jobs or [])
        self.finished: list[tuple[str, str, dict | None, str]] = []
        self.requeued = 0

    def claim_next(self) -> Job | None:
        return self.queue.pop(0) if self.queue else None

    def finish(self, job_id, state, result=None, error="") -> None:
        self.finished.append((job_id, state, result, error))

    def update(self, job_id, **fields) -> None:
        pass

    def cancel_requested(self, job_id) -> bool:
        return False

    def requeue_running(self) -> int:
        self.requeued += 1
        return 2


def _job(job_id: str = "j1", kind: str = "ingest") -> Job:
    return Job(id=job_id, kind=kind, state=JobState.RUNNING, book_id=2680,
               params={"reingest": False})


def test_run_once_dispatches_to_the_handler_for_the_kind() -> None:
    seen: list[int] = []

    def handler(job, progress):
        seen.append(job.book_id)
        return {"vectors": 3611}

    store = FakeStore([_job()])
    worker = JobWorker(store, JobRegistry(), {"ingest": handler})

    assert worker.run_once() is True
    assert seen == [2680]
    job_id, state, result, error = store.finished[0]
    assert (job_id, state, error) == ("j1", JobState.COMPLETED, "")
    assert result["vectors"] == 3611
    assert "took_seconds" in result


def test_run_once_on_an_empty_queue_reports_no_work() -> None:
    assert JobWorker(FakeStore(), JobRegistry(), {}).run_once() is False


def test_a_failing_handler_marks_the_job_failed_with_its_message() -> None:
    def explode(job, progress):
        raise ValueError("coverage 71.2% below 90%")

    store = FakeStore([_job()])
    JobWorker(store, JobRegistry(), {"ingest": explode}).run_once()
    _, state, _, error = store.finished[0]
    assert state == JobState.FAILED
    assert "coverage 71.2%" in error


def test_a_cancelled_handler_marks_the_job_cancelled_not_failed() -> None:
    def give_up(job, progress):
        raise JobCancelled("job j1 cancelled")

    store = FakeStore([_job()])
    JobWorker(store, JobRegistry(), {"ingest": give_up}).run_once()
    assert store.finished[0][1] == JobState.CANCELLED


def test_an_unknown_kind_fails_the_job_rather_than_the_worker() -> None:
    store = FakeStore([_job(kind="nonsense")])
    assert JobWorker(store, JobRegistry(), {}).run_once() is True
    assert store.finished[0][1] == JobState.FAILED
    assert "nonsense" in store.finished[0][3]


def test_the_handler_receives_a_reporter_bound_to_the_job() -> None:
    seen: list[str] = []
    store = FakeStore([_job()])
    JobWorker(store, JobRegistry(),
              {"ingest": lambda job, progress: seen.append(progress.job_id) or {}}
              ).run_once()
    assert seen == ["j1"]


def test_recover_requeues_whatever_a_restart_orphaned() -> None:
    store = FakeStore()
    assert JobWorker(store, JobRegistry(), {}).recover() == 2
    assert store.requeued == 1


def test_a_resumed_job_keeps_its_notes_through_the_run() -> None:
    class Recording(FakeStore):
        def __init__(self, jobs):
            super().__init__(jobs)
            self.notes: list = []

        def update(self, job_id, **fields) -> None:
            if "notes" in fields:
                self.notes = fields["notes"]

    job = _job()
    job.notes = ["resumed after: Codex quota unavailable; 429"]

    def handler(job, progress):
        progress.note("book 2680")
        return {}

    store = Recording([job])
    JobWorker(store, JobRegistry(), {"ingest": handler}).run_once()
    assert store.notes == ["resumed after: Codex quota unavailable; 429",
                           "book 2680"]


def test_a_finished_job_leaves_no_live_snapshot_behind() -> None:
    """A job resumed later must not replay its previous run's stage and
    counts to a new stream before the new run publishes anything."""
    def handler(job, progress):
        progress.plan(["1/1 annotate"])
        progress.begin_stage("1/1 annotate", total=3)
        raise RuntimeError("Codex quota unavailable; 429")

    registry = JobRegistry()
    JobWorker(FakeStore([_job()]), registry, {"ingest": handler}).run_once()
    assert registry.snapshot("j1") is None
