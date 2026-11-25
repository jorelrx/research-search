"""The derived graph: link a book, rebuild all of it, read a book's echoes.

Linking is a job (it reads every other book's vectors); reading is direct.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from domain.jobs.job import JobKind
from domain.thoughts.echo import book_of
from presentation.api.deps import get_container, get_jobs
from presentation.api.schemas.jobs import JobAccepted

router = APIRouter(tags=["graph"])


class EchoOut(BaseModel):
    fragment: str
    """This book's end of the edge, `"{book_id}:{path}"`."""
    other: str
    other_book_id: int
    score: float


class EchoesOut(BaseModel):
    book_id: int
    echoes: list[EchoOut]


def _store(request: Request):
    return get_jobs(request)


def _reader(request: Request):
    return get_container(request).echo_reader


def _exists(request: Request, book_id: int) -> bool:
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    return BookRepository().get(book_id) is not None


def _accepted(job_id: str) -> JobAccepted:
    return JobAccepted(job_id=job_id, state="queued",
                       events=f"/jobs/{job_id}/events")


@router.post("/books/{book_id}/link", response_model=JobAccepted, status_code=202)
def link(request: Request, book_id: int) -> JobAccepted:
    if not _exists(request, book_id):
        raise HTTPException(
            status_code=404,
            detail=f"book {book_id} has no text in Postgres — nothing to "
                   f"link. Ingest it first: POST /books/{book_id}/ingest")
    return _accepted(_store(request).enqueue(
        kind=JobKind.LINK, book_id=book_id, params={}))


@router.post("/admin/graph/rebuild", response_model=JobAccepted, status_code=202)
def rebuild(request: Request) -> JobAccepted:
    """Relinks every book, one at a time. Use it after the graph database was
    lost or its rules (`ECHO_*`) changed."""
    return _accepted(_store(request).enqueue(
        kind=JobKind.GRAPH_REBUILD, book_id=None, params={}))


@router.post("/admin/mind/project", response_model=JobAccepted, status_code=202)
def project_mind(request: Request) -> JobAccepted:
    """Replaces the graph's concepts, claims, authors and relations with what
    Postgres holds now. Run it after annotating, resolving or relating."""
    return _accepted(_store(request).enqueue(
        kind=JobKind.PROJECT_MIND, book_id=None, params={}))


@router.get("/books/{book_id}/echoes", response_model=EchoesOut)
def echoes(request: Request, book_id: int,
           limit: int = Query(50, ge=1, le=500)) -> EchoesOut:
    """Edges are stored oriented by the lower book id; here each one is turned
    so `fragment` is always the requested book's side."""
    out = []
    for echo in _reader(request).for_book(book_id, limit):
        mine, other = ((echo.src_key, echo.dst_key)
                       if book_of(echo.src_key) == book_id
                       else (echo.dst_key, echo.src_key))
        out.append(EchoOut(fragment=mine, other=other,
                           other_book_id=book_of(other), score=echo.score))
    return EchoesOut(book_id=book_id, echoes=out)
