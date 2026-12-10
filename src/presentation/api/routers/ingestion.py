"""Everything that changes the acervo.

Ingest and reindex take minutes, so they return 202 and a job. Delete is two
deletes and answers directly — wrapping it in a job would add a poll for work
that is already over.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from domain.jobs.job import JobKind
from infrastructure.config.settings import settings
from presentation.api.deps import get_container, get_jobs
from presentation.api.schemas.jobs import JobAccepted

log = logging.getLogger(__name__)

router = APIRouter(tags=["ingestion"])


class IngestIn(BaseModel):
    reingest: bool = False
    """Replace the stored book even when ingestion was already completed."""
    allow_low_coverage: bool = False
    """Explicitly accept text coverage below the configured minimum."""


class InheritIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    from_: str = Field(alias="from", min_length=1, max_length=32,
                       description="The acervo version to inherit the books of.")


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


@router.post("/admin/inherit", response_model=JobAccepted, status_code=202)
def inherit(request: Request, body: InheritIn) -> JobAccepted:
    """One `ingest` per completed book of another version that this one lacks.

    The source is only read, through a read-only connection of its own. Every
    refusal comes before anything is queued: the version this process serves
    or a malformed one is 422, a version without a database 404, a server
    that cannot be read 503."""
    version = body.from_
    if version == settings().acervo_version:
        raise HTTPException(status_code=422,
                            detail="cannot inherit from the version this process serves")
    try:
        exists = get_container(request).inherit_source.exists(version)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except Exception as error:                                         # noqa: BLE001
        log.warning("cannot read acervo %s to inherit from it", version, exc_info=True)
        raise HTTPException(status_code=503,
                            detail=f"cannot read acervo {version}: {error}") from error
    if not exists:
        raise HTTPException(status_code=404, detail=f"no database for acervo {version}")
    return _accepted(_store(request).enqueue(
        kind=JobKind.INHERIT_BOOKS, book_id=None, params={"from": version}))
