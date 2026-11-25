"""Relations between claims: relate a book, backfill the acervo, read them.

Relating is a job (it calls a model); reading is direct and never calls one.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from domain.jobs.job import JobKind
from presentation.api.deps import get_container, get_jobs
from presentation.api.schemas.jobs import JobAccepted
from presentation.api.schemas.relations import RelateIn, RelationsOut

router = APIRouter(tags=["relations"])


def _store(request: Request):
    return get_jobs(request)


def _reader(request: Request):
    return get_container(request).relations


def _exists(request: Request, book_id: int) -> bool:
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    return BookRepository().get(book_id) is not None


def _accepted(job_id: str) -> JobAccepted:
    return JobAccepted(job_id=job_id, state="queued",
                       events=f"/jobs/{job_id}/events")


@router.post("/books/{book_id}/relate", response_model=JobAccepted,
             status_code=202)
def relate(request: Request, book_id: int,
           body: RelateIn | None = None) -> JobAccepted:
    """Judges the book's echo pairs with books of other authors whose claims
    share a concept, and keeps the relations whose quotes check out."""
    if not _exists(request, book_id):
        raise HTTPException(status_code=404, detail=f"book {book_id} not ingested")
    body = body or RelateIn()
    return _accepted(_store(request).enqueue(
        kind=JobKind.RELATE, book_id=book_id, params={"force": body.force}))


@router.post("/admin/relations/backfill", response_model=JobAccepted,
             status_code=202)
def backfill(request: Request) -> JobAccepted:
    """Relates every book, one at a time. Stops (job `failed`) when the
    provider runs out of quota; rerun it to continue where it stopped."""
    return _accepted(_store(request).enqueue(
        kind=JobKind.RELATE_BACKFILL, book_id=None, params={}))


@router.get("/books/{book_id}/relations", response_model=RelationsOut)
def relations(request: Request, book_id: int,
              limit: int = Query(50, ge=1, le=500)) -> RelationsOut:
    if not _exists(request, book_id):
        raise HTTPException(status_code=404, detail=f"book {book_id} not ingested")
    return RelationsOut(book_id=book_id, **_reader(request).summary(book_id, limit))
