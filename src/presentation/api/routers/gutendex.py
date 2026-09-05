"""The two endpoints that reach outside the acervo.

Both are synchronous even though both do network I/O. `/discover` is one
Gutendex call. `/books/{id}/parse` fetches the HTML and parses it, which takes
seconds — but it writes nothing, so making it a job would buy durability for
work nobody needs to resume.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from presentation.api.deps import get_container
from presentation.api.schemas.books import (
    CandidateOut, DiscoverOut, DivisionOut, ParseOut,
)
from shared.exceptions import SourceNotFound

router = APIRouter(tags=["discovery"])


def _discover(request: Request):
    return get_container(request).discover_books


def _parse(request: Request):
    return get_container(request).parse_document


def _books(request: Request):
    """`Container` has no `books` field — `books.py` reaches straight for the
    repository the same way, inline, rather than adding one for a single
    caller."""
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    return BookRepository()


def _candidate_of(row: dict, ingested_ids: set[int]) -> CandidateOut:
    """`DiscoverBooks` hands back raw Gutendex API results, not a shape tailored
    to this endpoint: `authors` there is a list of `{"name": ..., ...}` objects
    (Gutendex's own contributor records), and there is no `ingested` flag —
    Gutendex has no idea what this acervo has ingested. Flatten the former;
    the latter is decided against the acervo's own catalogue (`ingested_ids`),
    never trusted from the row itself — nothing in the Gutendex response could
    tell it apart from a hardcoded default. A test double that hands back an
    already-flat `authors: [str, ...]` list passes through unchanged.
    """
    authors = row.get("authors", [])
    if authors and isinstance(authors[0], dict):
        authors = [author.get("name", "") for author in authors]
    return CandidateOut(
        id=row["id"], title=row.get("title", ""), authors=authors,
        languages=row.get("languages", []), subjects=row.get("subjects", []),
        download_count=row.get("download_count"),
        ingested=row["id"] in ingested_ids,
    )


def _tree_of(structure) -> list[dict]:
    """The parsed structure as the same shape `/books/{id}/divisions` returns,
    so a caller comparing a parse against what was ingested compares like
    with like.

    `domain.parsing.book_structure.Division` nests its children under
    `divisions`, not `children`, and carries no `voice` or `word_count` of its
    own — those are computed at write time (`BookRepository._voice_of`, and a
    word count summed from fragments, which do not exist yet for a parse that
    writes nothing). `word_count` here is instead summed straight from the
    division's own paragraphs — real data available on the structure, not a
    persisted aggregate — and `voice` falls back to `"author"`, matching the
    common case (`role == "content"`).
    """
    def node(division) -> dict:
        word_count = getattr(division, "word_count", None)
        if word_count is None:
            word_count = sum(
                getattr(paragraph, "word_count", 0)
                for paragraph in getattr(division, "paragraphs", [])
            )
        return {
            "path": division.path, "title": division.title,
            "label": getattr(division, "label", ""), "depth": division.depth,
            "type": division.type, "role": division.role,
            "voice": getattr(division, "voice", "author"),
            "synthetic": getattr(division, "synthetic", False),
            "confidence": getattr(division, "confidence", None),
            "fragment_count": 0, "word_count": word_count,
            "children": [
                node(child)
                for child in getattr(division, "divisions", None)
                or getattr(division, "children", [])
            ],
        }
    return [node(division) for division in structure.divisions]


@router.get("/discover", response_model=DiscoverOut)
def discover(request: Request, q: str = Query(min_length=1),
             refresh: bool = Query(
                 default=False,
                 description="Re-ask Gutendex instead of serving the cached "
                             "answer, and rewrite the cache entry.")) -> DiscoverOut:
    answer = _discover(request)(q, refresh=refresh)
    ingested_ids = set(_books(request).all_ids())
    return DiscoverOut(
        query=q,
        candidates=[_candidate_of(row, ingested_ids)
                    for row in answer.get("results", [])],
        fronts=answer.get("fronts", {}),
    )


@router.get("/books/{book_id}/parse", response_model=ParseOut)
def parse_book(request: Request, book_id: int, tree: bool = True) -> ParseOut:
    """Parse without writing. The coverage gate lives in ingestion, not here —
    this endpoint exists precisely to see a low coverage before committing to it.
    """
    try:
        structure = _parse(request)(book_id)
    except SourceNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error

    diagnostics = structure.diagnostics
    return ParseOut(
        book_id=book_id, title=structure.title,
        strategy=diagnostics.strategy, confidence=diagnostics.confidence,
        coverage=diagnostics.text_coverage, warnings=list(diagnostics.warnings),
        divisions=[DivisionOut(**node) for node in _tree_of(structure)] if tree else [],
    )
