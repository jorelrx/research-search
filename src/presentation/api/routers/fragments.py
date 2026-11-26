"""`GET /fragments` — filter only, no question.

Nothing here reaches the scorer that turns a question into a vector: without
a `q` there is no vector to produce, so a listing must not pay for one.
Reading order is `(book_id, global_order)`, which is the index
`fragment_order` already provides.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from domain.retrieval.filters import Filters
from presentation.api.schemas.books import FragmentOut, FragmentPageOut

router = APIRouter(tags=["catalogue"])


def _fragments(request: Request):
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )
    return FragmentRepository()


@router.get("/fragments", response_model=FragmentPageOut)
def list_fragments(
    request: Request,
    book: list[int] = Query(default=[]),
    author: list[str] = Query(default=[]),
    language: str | None = None,
    role: str | None = None,
    voice: str | None = None,
    division: str | None = Query(
        default=None, description="A division path of the one `book`: every fragment "
                                  "of it and of its subdivisions, indexable or not, in "
                                  "reading order."),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> FragmentPageOut:
    filters = Filters(books=list(book), authors=list(author), language=language,
                      role=role, voice=voice)
    repository = _fragments(request)
    if division is not None:
        if len(book) != 1:
            raise HTTPException(status_code=422, detail="division needs exactly one book")
        if not repository.has_division(book[0], division):
            raise HTTPException(status_code=404,
                                detail=f"no division '{division}' in book {book[0]}")
    total, items = repository.page(filters, limit, offset, division=division)
    return FragmentPageOut(total=total, limit=limit, offset=offset, items=[
        FragmentOut(book_id=f.book_id, path=f.path, breadcrumb=f.breadcrumb,
                    text=f.text, role=f.role, voice=f.voice,
                    language=f.language, word_count=f.word_count,
                    anchor=f.anchor, indexable=f.indexable)
        for f in items
    ])
