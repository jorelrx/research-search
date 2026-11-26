"""Finding *where* to look, before looking.

`/books/search` scores the catalogue entry — title, authors, subjects — not the
text. A book that discusses stoicism at length but is catalogued only as
"Ethics" will not appear here, and that is a known, accepted trade (see the
spec). The intended flow is two calls:

    GET /books/search?q=estoicismo         -> find 2680
    GET /search?q=o que é dever&book=2680  -> take the material

`/divisions/search` reads `division_tsv`, a GIN index that has existed since
the refactor and that nothing queried until now.
"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request

from domain.retrieval.filters import Filters
from presentation.api.deps import get_container
from presentation.api.schemas.books import (
    BookMatch, BookSearchOut, DivisionMatch, DivisionSearchOut,
)

router = APIRouter(tags=["search"])


def _book_vectors(request: Request):
    return get_container(request).book_vectors


def _model(request: Request):
    return get_container(request).embedding_model


def _books(request: Request):
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    return BookRepository()


def _divisions(request: Request):
    from infrastructure.persistence.postgres.repositories.division_repository import (
        DivisionRepository,
    )
    return DivisionRepository()


@router.get("/books/search", response_model=BookSearchOut)
def search_books(
    request: Request,
    q: str = Query(min_length=1),
    language: str | None = None,
    author: list[str] = Query(default=[]),
    limit: int = Query(default=20, ge=1, le=100),
) -> BookSearchOut:
    dense, sparse = _model(request).encode_query(q)
    hits = _book_vectors(request).search(
        dense, sparse, Filters(authors=list(author), language=language), limit)

    books, repository = [], _books(request)
    for hit in hits:
        book = repository.get(hit.book_id)
        if book is None:
            # Vector without a row: a delete that got half done. Skipping is
            # right — the alternative is a result nothing can be read from.
            continue
        metadata = repository.metadata_for(hit.book_id)
        books.append(BookMatch(
            book_id=book.id, title=book.title, subtitle=book.subtitle,
            authors=metadata.authors if metadata else [],
            languages=metadata.languages if metadata else [],
            subjects=metadata.subjects if metadata else [],
            score=hit.score, url=book.gutenberg_url))
    return BookSearchOut(query=q, books=books)


@router.get("/divisions/search", response_model=DivisionSearchOut)
def search_divisions(
    request: Request,
    q: str = Query(min_length=1),
    book: int | None = None,
    limit: int = Query(default=20, ge=1, le=100),
) -> DivisionSearchOut:
    divisions = _divisions(request)
    rows = divisions.search_titles(q, limit=limit, book_id=book)
    warnings = []
    configs = divisions.stopword_configs(q, book_id=book)
    if configs:
        warnings.append(f"q has only stopwords in {', '.join(configs)}: titles in "
                        f"those languages cannot match it")
    return DivisionSearchOut(query=q, divisions=[DivisionMatch(**row) for row in rows],
                             warnings=warnings)
