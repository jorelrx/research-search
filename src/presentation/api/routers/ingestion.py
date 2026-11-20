"""Everything that changes the acervo.

Ingest and reindex take minutes, so they return 202 and a job. Delete is two
deletes and answers directly — wrapping it in a job would add a poll for work
that is already over.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from domain.jobs.job import JobKind
from presentation.api.deps import get_container, get_jobs
from presentation.api.schemas.jobs import JobAccepted

router = APIRouter(tags=["ingestion"])


class IngestIn(BaseModel):
    reingest: bool = False
    """Replace the stored book even when ingestion was already completed."""
    allow_low_coverage: bool = False
    """Explicitly accept text coverage below the configured minimum."""


def _store(request: Request):
    return get_jobs(request)


def _remove(request: Request):
    return get_container(request).remove_book


def _exists(request: Request, book_id: int) -> bool:
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    return BookRepository().get(book_id) is not None


def _accepted(job_id: str) -> JobAccepted:
    return JobAccepted(job_id=job_id, state="queued",
                       events=f"/jobs/{job_id}/events")


@router.post("/books/{book_id}/ingest", response_model=JobAccepted, status_code=202)
def ingest(request: Request, book_id: int,
           body: IngestIn | None = None) -> JobAccepted:
    """No existence check: ingesting a book the acervo has never seen is the
    normal case, and whether Gutendex has it is the job's discovery, not this
    handler's."""
    body = body or IngestIn()
    return _accepted(_store(request).enqueue(
        kind=JobKind.INGEST, book_id=book_id, params={
            "reingest": body.reingest,
            "allow_low_coverage": body.allow_low_coverage}))


@router.post("/books/{book_id}/reindex", response_model=JobAccepted, status_code=202)
def reindex(request: Request, book_id: int) -> JobAccepted:
    if not _exists(request, book_id):
        raise HTTPException(
            status_code=404,
            detail=f"book {book_id} has no text in Postgres — nothing to "
                   f"reindex. Ingest it first: POST /books/{book_id}/ingest")
    return _accepted(_store(request).enqueue(
        kind=JobKind.REINDEX, book_id=book_id, params={}))


@router.delete("/books/{book_id}")
def remove(request: Request, book_id: int) -> dict:
    if not _exists(request, book_id):
        raise HTTPException(status_code=404, detail=f"book {book_id} not ingested")
    _remove(request)(book_id)
    return {"book_id": book_id, "removed": True}


@router.post("/admin/book-vectors/backfill", response_model=JobAccepted,
             status_code=202)
def backfill(request: Request, all: bool = False) -> JobAccepted:
    """One embed per book, for books that have no catalogue vector yet.

    `all=true` re-encodes every book. Use it after changing what
    `book_embedding_text` produces — nothing else invalidates these vectors.
    """
    return _accepted(_store(request).enqueue(
        kind=JobKind.BACKFILL, book_id=None, params={"all": all}))
