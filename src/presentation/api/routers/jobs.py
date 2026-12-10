"""Job state, and the stream that follows it.

The stream emits **state snapshots, not a log**: each frame is the whole job,
so a slow client that misses frames loses nothing — only the latest matters.
That is also why the registry can drop frames under backpressure without any
recovery logic here.
"""
from __future__ import annotations

import json
import queue

from fastapi import APIRouter, HTTPException, Request, Response
from sse_starlette.sse import EventSourceResponse

from domain.jobs.job import RESUMABLE_STATES, TERMINAL_STATES, Job, JobKind, JobState
from presentation.api.deps import get_container, get_jobs, get_registry
from presentation.api.schemas.jobs import JobListOut, JobOut

router = APIRouter(tags=["jobs"])

_HEARTBEAT_SECONDS = 15.0


def _store(request: Request):
    return get_jobs(request)


def _to_out(job: Job) -> JobOut:
    return JobOut(**job.__dict__)


@router.get("/jobs", response_model=JobListOut)
def list_jobs(request: Request, limit: int = 50,
              state: JobState | None = None,
              kind: JobKind | None = None,
              book_id: int | None = None) -> JobListOut:
    """Newest first, narrowed by the columns the job table actually has.

    Typed as the enums on purpose: a misspelt `state` is a 422 rather than an
    empty list, which a caller would read as "no such jobs" and believe.
    """
    jobs = _store(request).list_jobs(limit, state=state, kind=kind,
                                     book_id=book_id)
    return JobListOut(jobs=[_to_out(job) for job in jobs])


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(request: Request, job_id: str) -> JobOut:
    job = _store(request).get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"no job {job_id!r}")
    return _to_out(job)


@router.delete("/jobs/{job_id}")
def cancel_job(request: Request, job_id: str, response: Response) -> dict:
    """Queued: finished outright, nothing is running. Running: the flag goes up
    and `JobProgress.advance` raises at the next fragment. Finished: 409 —
    there is nothing to stop, and pretending otherwise hides a client bug."""
    store = _store(request)
    job = store.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"no job {job_id!r}")

    if job.state in TERMINAL_STATES:
        raise HTTPException(status_code=409,
                            detail=f"job {job_id} already {job.state}")

    if job.state == JobState.QUEUED:
        store.finish(job_id, JobState.CANCELLED, error="cancelled before it started")
        return {"job_id": job_id, "state": JobState.CANCELLED}

    store.request_cancel(job_id)
    response.status_code = 202
    return {"job_id": job_id, "state": job.state, "cancel_requested": True}


_RESUMABLE = RESUMABLE_STATES


def _attempt_state(request: Request, attempt_id: int) -> str | None:
    attempt = get_container(request).growth_books.attempt(attempt_id)
    return attempt.state if attempt is not None else None


def _settled_growth_ingest(request: Request, job: Job) -> str | None:
    """Why a growth ingest may not be resumed, or None.

    Its `growth_followup` runs right behind it (FIFO) and ends the attempt.
    Once it has, a resumed ingest would bring the book in with no
    `growth_book` row — no mind, no growth gold, no check of its gap — and
    nothing would ever follow it again. While the attempt is still
    `pending` (the followup still queued), the resumed ingest keeps its
    place ahead of the followup, which then reads how it ended."""
    attempt_id = job.params.get("attempt_id") if job.kind == JobKind.INGEST else None
    if attempt_id is None:
        return None
    state = _attempt_state(request, int(attempt_id))
    if state == "pending":
        return None
    return (f"growth ingest: its followup already settled attempt {attempt_id} "
            f"({state}); the next growth cycle relaunches the gap")


@router.post("/jobs/{job_id}/resume", status_code=202)
def resume_job(request: Request, job_id: str) -> dict:
    """A failed, cancelled or quota-stopped job back in the queue — the same id, kind,
    book and params. The work resumes from what was written, as after a
    restart (`requeue_running`): annotation skips what is annotated, the
    relation skips judged pairs, `growth_mind` goes on from each book's
    phase. For `growth_cycle` and `tune_search` the id keys the LLM budget,
    so the resumed run spends only what is left. `reindex` and
    `graph_rebuild` wipe before rebuilding: for them it is a redo.

    It keeps its place by the original `created_at`, ahead of jobs queued
    after it. Any other state is 409, also when a concurrent call resumed it
    first."""
    store = _store(request)
    job = store.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"no job {job_id!r}")
    if job.state in _RESUMABLE:
        refusal = _settled_growth_ingest(request, job)
        if refusal is not None:
            raise HTTPException(status_code=409, detail=refusal)
    if job.state not in _RESUMABLE or store.resume(job_id) is None:
        current = store.get(job_id)
        state = current.state if current is not None else job.state
        raise HTTPException(
            status_code=409,
            detail=f"job {job_id} is {state}; only failed, cancelled or quota-stopped jobs resume")
    return {"job_id": job_id, "state": JobState.QUEUED,
            "events": f"/jobs/{job_id}/events"}


def _stream_job_events(job_id: str, store, registry):
    """One frame per state change, until the job reaches a terminal state.

    Pulled out of `job_events` (rather than a nested closure) so a test can
    drive it directly with `next()`/`close()` instead of going through a real
    HTTP disconnect — the exact case this generator's cleanup has to get
    right for.
    """
    # Already over: one frame from Postgres and out. Never hang a client on
    # a job that will produce no further events.
    current = store.get(job_id)
    if current is not None and current.state in TERMINAL_STATES:
        yield {"event": "state", "data": _to_out(current).model_dump_json()}
        # Confirmed terminal: no more subscribers will ever need this
        # snapshot. Safe to drop even though this generator never
        # subscribed to the registry.
        registry.drop(job_id)
        return

    listener = registry.subscribe(job_id)
    try:
        snapshot = registry.snapshot(job_id)
        if snapshot is not None:
            yield {"event": "progress", "data": json.dumps(snapshot)}
        while True:
            try:
                frame = listener.get(timeout=_HEARTBEAT_SECONDS)
            except queue.Empty:
                # Proxies and browsers drop a silent stream. A comment
                # frame keeps it open without pretending progress happened.
                yield {"event": "heartbeat", "data": "{}"}
                latest = store.get(job_id)
                if latest is not None and latest.state in TERMINAL_STATES:
                    yield {"event": "state",
                           "data": _to_out(latest).model_dump_json()}
                    registry.drop(job_id)
                    return
                continue

            yield {"event": "progress", "data": json.dumps(frame)}
            latest = store.get(job_id)
            if latest is not None and latest.state in TERMINAL_STATES:
                yield {"event": "state", "data": _to_out(latest).model_dump_json()}
                registry.drop(job_id)
                return
    finally:
        # Unsubscribing is always correct, no matter why the generator
        # exited (client disconnect, terminal state, exception). Dropping
        # the snapshot is NOT: another subscriber may still be watching a
        # job that is still running, so `drop()` only happens above, on
        # branches that have already confirmed terminal state.
        registry.unsubscribe(job_id, listener)


@router.get("/jobs/{job_id}/events")
def job_events(request: Request, job_id: str):
    store, registry = _store(request), get_registry(request)
    job = store.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"no job {job_id!r}")

    return EventSourceResponse(_stream_job_events(job_id, store, registry))
