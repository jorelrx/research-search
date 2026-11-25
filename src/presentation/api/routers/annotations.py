"""LLM annotation: annotate a book, backfill the acervo, read what was kept.

Annotating is a job (it calls a model); reading is direct and never calls one.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from domain.jobs.job import JobKind
from presentation.api.deps import get_container, get_jobs
from presentation.api.schemas.annotations import (
    AnnotateIn, AnnotationsOut, ResolveConceptsIn,
)
from presentation.api.schemas.jobs import JobAccepted

router = APIRouter(tags=["annotations"])


def _store(request: Request):
    return get_jobs(request)


def _reader(request: Request):
    return get_container(request).annotations


def _exists(request: Request, book_id: int) -> bool:
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    return BookRepository().get(book_id) is not None


def _accepted(job_id: str) -> JobAccepted:
    return JobAccepted(job_id=job_id, state="queued",
                       events=f"/jobs/{job_id}/events")


@router.post("/books/{book_id}/annotate", response_model=JobAccepted,
             status_code=202)
def annotate(request: Request, book_id: int,
             body: AnnotateIn | None = None) -> JobAccepted:
    if not _exists(request, book_id):
        raise HTTPException(
            status_code=404,
            detail=f"book {book_id} has no text in Postgres — nothing to "
                   f"annotate. Ingest it first: POST /books/{book_id}/ingest")
    body = body or AnnotateIn()
    params: dict = {"force": body.force}
    if body.paths is not None:
        params["paths"] = body.paths
    return _accepted(_store(request).enqueue(
        kind=JobKind.ANNOTATE, book_id=book_id, params=params))


@router.post("/admin/annotations/backfill", response_model=JobAccepted,
             status_code=202)
def backfill(request: Request) -> JobAccepted:
    """Annotates every book, one at a time. Stops (job `failed`) when the
    provider runs out of quota; rerun it to continue where it stopped."""
    return _accepted(_store(request).enqueue(
        kind=JobKind.ANNOTATE_BACKFILL, book_id=None, params={}))


@router.get("/books/{book_id}/annotations", response_model=AnnotationsOut)
def annotations(request: Request, book_id: int,
                limit: int = Query(50, ge=1, le=500)) -> AnnotationsOut:
    if not _exists(request, book_id):
        raise HTTPException(status_code=404, detail=f"book {book_id} not ingested")
    summary = _reader(request).summary(book_id, limit)
    return AnnotationsOut(book_id=book_id, **summary)


@router.post("/admin/concepts/resolve", response_model=JobAccepted,
             status_code=202)
def resolve_concepts(request: Request,
                     body: ResolveConceptsIn | None = None) -> JobAccepted:
    """Merges concepts that name the same notion across books: by label vector
    score, and by an LLM judge for the pairs in doubt. `dry_run` decides and
    reports without writing to Postgres."""
    body = body or ResolveConceptsIn()
    return _accepted(_store(request).enqueue(
        kind=JobKind.RESOLVE_CONCEPTS, book_id=None,
        params={"dry_run": body.dry_run}))
