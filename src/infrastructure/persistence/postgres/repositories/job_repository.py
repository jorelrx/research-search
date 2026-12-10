"""Job persistence: the queue, the history, and the durable half of progress.

The live half lives in memory (`presentation/api/registry.py`) because
`advance()` fires once per fragment and an UPDATE per call would be thousands
per book. This table is written on enqueue, on start, on every stage change, on
a one-second throttle, and at the end.
"""
from __future__ import annotations

import json
import uuid

from domain.jobs.job import Job, JobState
from infrastructure.persistence.postgres.connection import connect

_COLUMNS = """id, kind, book_id, params, state, stages, stage, stage_index,
              done, total, detail, notes, result, error, cancel_requested,
              created_at, started_at, finished_at"""

_UPDATABLE = ("stages", "stage", "stage_index", "done", "total", "detail", "notes")


def _row_to_job(row) -> Job:
    return Job(
        id=row[0], kind=row[1], book_id=row[2], params=row[3] or {},
        state=row[4], stages=list(row[5] or []), stage=row[6] or "",
        stage_index=row[7], done=row[8], total=row[9], detail=row[10] or "",
        notes=list(row[11] or []), result=row[12], error=row[13] or "",
        cancel_requested=row[14], created_at=row[15], started_at=row[16],
        finished_at=row[17],
    )


class JobRepository:
    """Implements domain.jobs.ports.JobStore."""

    def enqueue(self, kind: str, book_id: int | None, params: dict) -> str:
        job_id = uuid.uuid4().hex[:12]
        with connect() as connection:
            connection.execute(
                "INSERT INTO job (id, kind, book_id, params, state) "
                "VALUES (%s, %s, %s, %s, %s)",
                (job_id, kind, book_id, json.dumps(params), JobState.QUEUED))
        return job_id

    def get(self, job_id: str) -> Job | None:
        with connect() as connection:
            row = connection.execute(
                f"SELECT {_COLUMNS} FROM job WHERE id = %s", (job_id,)).fetchone()
        return _row_to_job(row) if row else None

    def list_jobs(self, limit: int = 50, *, state: str | None = None,
                  kind: str | None = None,
                  book_id: int | None = None) -> list[Job]:
        """The filters go in the WHERE, not into a slice of the page: the one
        `queued` job behind fifty finished ones has to come back."""
        clauses: list[str] = []
        values: dict = {"limit": limit}
        for name, value in (("state", state), ("kind", kind),
                            ("book_id", book_id)):
            if value is None:
                continue
            clauses.append(f"{name} = %({name})s")
            values[name] = str(value) if name != "book_id" else int(value)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with connect() as connection:
            rows = connection.execute(
                f"SELECT {_COLUMNS} FROM job{where} "
                f"ORDER BY created_at DESC LIMIT %(limit)s", values).fetchall()
        return [_row_to_job(row) for row in rows]

    def claim_next(self) -> Job | None:
        """SKIP LOCKED costs nothing with one worker, and is exactly what lets
        the worker become a separate process later with no code change."""
        with connect() as connection:
            row = connection.execute(
                f"""
                UPDATE job SET state = %s, started_at = now()
                 WHERE id = (SELECT id FROM job WHERE state = %s
                              ORDER BY created_at LIMIT 1
                              FOR UPDATE SKIP LOCKED)
                RETURNING {_COLUMNS}
                """,
                (JobState.RUNNING, JobState.QUEUED)).fetchone()
        return _row_to_job(row) if row else None

    def update(self, job_id: str, **fields) -> None:
        columns = [name for name in _UPDATABLE if name in fields]
        if not columns:
            return
        assignments = ", ".join(f"{name} = %({name})s" for name in columns)
        values = {name: fields[name] for name in columns}
        for name in ("stages", "notes"):
            if name in values:
                values[name] = json.dumps(values[name])
        with connect() as connection:
            connection.execute(
                f"UPDATE job SET {assignments} WHERE id = %(job_id)s",
                {**values, "job_id": job_id})

    def finish(self, job_id: str, state: str, result: dict | None = None,
               error: str = "") -> None:
        with connect() as connection:
            connection.execute(
                "UPDATE job SET state = %s, result = %s, error = %s, "
                "finished_at = now() WHERE id = %s",
                (state, json.dumps(result) if result is not None else None,
                 error, job_id))

    def resume(self, job_id: str) -> Job | None:
        """A failed, cancelled or quota-stopped job back in the queue, same id and params.

        Safe for the same reason as `requeue_running`: the work resumes from
        what was written. The state test sits in the WHERE, so a second click
        finds nothing to resume. The note is built from the row *before* the
        update (SET reads the old values). The cancel flag goes down: left up,
        `JobProgress.advance` would stop the resumed run at once."""
        with connect() as connection:
            row = connection.execute(
                f"""
                UPDATE job
                   SET state = %(queued)s, cancel_requested = false,
                       error = '', result = NULL,
                       started_at = NULL, finished_at = NULL,
                       notes = notes || jsonb_build_array(
                           CASE WHEN state = %(cancelled)s
                                THEN 'resumed after cancel'
                                WHEN state = %(quota)s
                                THEN 'resumed after quota'
                                ELSE 'resumed after: '
                                     || coalesce(nullif(error, ''),
                                                 '(no error recorded)')
                           END)
                 WHERE id = %(id)s AND state IN (%(failed)s, %(cancelled)s, %(quota)s)
                RETURNING {_COLUMNS}
                """,
                {"queued": JobState.QUEUED, "failed": JobState.FAILED,
                 "cancelled": JobState.CANCELLED, "quota": JobState.QUOTA_EXHAUSTED,
                 "id": job_id}).fetchone()
        return _row_to_job(row) if row else None

    def request_cancel(self, job_id: str) -> None:
        """Only raises the flag. A running job stops when `JobProgress.advance`
        next reads it; a queued one is finished outright by the caller."""
        with connect() as connection:
            connection.execute(
                "UPDATE job SET cancel_requested = true WHERE id = %s", (job_id,))

    def cancel_requested(self, job_id: str) -> bool:
        """Read on every `advance`, so it stays one primary-key lookup."""
        with connect() as connection:
            row = connection.execute(
                "SELECT cancel_requested FROM job WHERE id = %s",
                (job_id,)).fetchone()
        return bool(row[0]) if row else False

    def requeue_running(self) -> int:
        """Whatever was running when the process died goes back in the queue.

        Safe because the work is resumable: `IngestBook._decide` skips a book
        already completed without touching the network, and the vector stage
        asks Qdrant which windows exist and encodes only what is missing.
        """
        with connect() as connection:
            rows = connection.execute(
                "UPDATE job SET state = %s, started_at = NULL "
                "WHERE state = %s RETURNING id",
                (JobState.QUEUED, JobState.RUNNING)).fetchall()
        return len(rows)
