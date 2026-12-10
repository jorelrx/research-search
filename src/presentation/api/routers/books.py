"""The catalogue: what is in the acervo, and what is in each book."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from infrastructure.persistence.postgres.repositories.division_repository import (
    DivisionRepository,
)
from infrastructure.persistence.postgres.repositories.ingestion_repository import (
    IngestionStateRepository,
)
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)
from presentation.api.deps import get_container, get_jobs
from presentation.api.schemas.books import (
    BookDetail, BookListOut, BookProcessOut, BookSummary, DivisionTreeOut, FragmentOut,
)

router = APIRouter(tags=["catalogue"])

_DENSE_SAMPLE = 64


def _books(request: Request):
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    return BookRepository()


def _fragments(request: Request):
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )
    return FragmentRepository()


def _process(request: Request):
    from infrastructure.persistence.postgres.repositories.book_process_repository import (
        BookProcessRepository,
    )
    return BookProcessRepository()


def _divisions(request: Request):
    return DivisionRepository()


def _authors_of(books_repository, book_id: int) -> list[str]:
    """`metadata_for` is a `BookRepository` method, not part of the minimal
    fake a unit test wires in place of it — read it defensively so a fake
    that only covers `list_all`/`get` still works."""
    metadata_for = getattr(books_repository, "metadata_for", None)
    if metadata_for is None:
        return []
    metadata = metadata_for(book_id)
    return list(metadata.authors) if metadata else []


def _stage_of(book_id: int) -> str:
    state = IngestionStateRepository().state_of(book_id)
    return state.stage if state else ""


def _dense_of(book_id: int) -> str:
    """Sampled per book, the same 64 the CLI's `list` used.

    A sample is not proof — sampling is what let the index die twice — but the
    sweep belongs to `tests/test_dense_integrity_live.py`, not to a listing.
    """
    try:
        zeroed, inspected = FragmentVectorRepository().zero_dense(
            book_id=book_id, limit=_DENSE_SAMPLE)
    except Exception:                                              # noqa: BLE001
        return "unknown"
    if inspected == 0:
        return "empty"
    if zeroed == 0:
        return "ok"
    return "DEAD" if zeroed == inspected else f"{zeroed}/{inspected}"


def _reported_stage(stage: str, dense: str) -> str:
    """Fold a bad dense sample into the stage, the way the deleted CLI
    listing command did (`displayed_stage = "corrupt"` whenever `zeroed` was
    nonzero).

    `"empty"` (nothing to sample) and `"unknown"` (the sample itself failed —
    e.g. Qdrant unreachable) are not evidence of corruption, only of an
    inconclusive check, so only `"DEAD"` and a partial `"N/M"` reading
    override the stage.
    """
    if dense not in ("ok", "empty", "unknown"):
        return "corrupt"
    return stage


@router.get("/books", response_model=BookListOut)
def list_books(request: Request) -> BookListOut:
    books_repository = _books(request)
    books = books_repository.list_all()
    catalogue = books_repository.catalogue_for_all()
    summaries = []
    for b in books:
        dense = _dense_of(b.id)
        entry = catalogue.get(b.id, {})
        summaries.append(BookSummary(
            id=b.id, title=b.title, languages=entry.get("languages", []),
            subjects=entry.get("subjects", []),
            fragments=entry.get("fragments"), mind_phase=entry.get("mind_phase"),
            stage=_reported_stage(_stage_of(b.id), dense), dense=dense))
    return BookListOut(total=len(books), books=summaries)


@router.get("/books/{book_id}", response_model=BookDetail)
def get_book(request: Request, book_id: int) -> BookDetail:
    books_repository = _books(request)
    book = books_repository.get(book_id)
    if book is None:
        raise HTTPException(status_code=404, detail=f"book {book_id} not ingested")
    dense = _dense_of(book_id)
    catalogue = books_repository.catalogue_for(book_id)
    return BookDetail(
        id=book.id, title=book.title, subtitle=book.subtitle,
        authors=_authors_of(books_repository, book_id),
        languages=catalogue["languages"], subjects=catalogue["subjects"],
        shelves=catalogue["shelves"], summaries=catalogue["summaries"],
        formats=catalogue["formats"], editors=catalogue["editors"],
        publication_year=book.publication_year, url=book.gutenberg_url,
        fragments=catalogue.get("fragments"), mind_phase=catalogue.get("mind_phase"),
        stage=_reported_stage(_stage_of(book_id), dense), dense=dense,
    )


@router.get("/books/{book_id}/process", response_model=BookProcessOut)
def book_process(request: Request, book_id: int) -> BookProcessOut:
    """What the pipeline did to the book: the newest ingest job (its stages),
    the mind phase, the annotation and relation counts, and the gap analyses
    that looked at it. Relation pairs are counted on either side of the book."""
    from infrastructure.annotation.llm_annotator import PROMPT_VERSION
    from infrastructure.config.settings import settings

    if _books(request).get(book_id) is None:
        raise HTTPException(status_code=404, detail=f"book {book_id} not ingested")
    process = _process(request)
    jobs = get_jobs(request).list_jobs(1, kind="ingest", book_id=book_id)
    ingestion = None
    if jobs:
        job = jobs[0]
        ingestion = {"job_id": job.id, "state": str(job.state), "stages": job.stages,
                     "stage": job.stage, "error": job.error,
                     "finished_at": job.finished_at}
    analyses = get_container(request).gap_analyses.for_book(book_id)
    return BookProcessOut(
        book_id=book_id, ingestion=ingestion, mind=process.mind(book_id),
        annotation=process.annotation(book_id, PROMPT_VERSION,
                                      settings().annotate_min_words),
        relations=process.relations(book_id),
        analyses=[{"gap_id": a["gap_id"], "analysis_id": a["id"], "stage": a["stage"],
                   "created_at": a["created_at"]} for a in analyses])


@router.get("/books/{book_id}/divisions", response_model=DivisionTreeOut)
def book_divisions(request: Request, book_id: int) -> DivisionTreeOut:
    if _books(request).get(book_id) is None:
        raise HTTPException(status_code=404, detail=f"book {book_id} not ingested")
    return DivisionTreeOut(book_id=book_id,
                           divisions=_divisions(request).tree(book_id))


@router.get("/books/{book_id}/fragments/{path}", response_model=FragmentOut)
def get_fragment(request: Request, book_id: int, path: str,
                 radius: int = Query(default=1, ge=0, le=5),
                 claims: bool = Query(default=False, description="Attach the claims "
                                      "anchored in the fragment (Postgres only).")
                 ) -> FragmentOut:
    """One passage by canonical path — the citation endpoint."""
    repository = _fragments(request)
    fragment = repository.one(book_id, path)
    if fragment is None:
        raise HTTPException(status_code=404,
                            detail=f"no fragment {path!r} in book {book_id}")
    around = repository.neighbours(book_id, fragment.global_order, radius) if radius else []
    return FragmentOut(
        book_id=fragment.book_id, path=fragment.path,
        breadcrumb=fragment.breadcrumb, text=fragment.text, role=fragment.role,
        voice=fragment.voice, language=fragment.language,
        word_count=fragment.word_count, anchor=fragment.anchor,
        neighbours=[f.text for f in around],
        claims=get_container(request).concepts.claims_for(
            [(fragment.book_id, fragment.path)]).get(
                (fragment.book_id, fragment.path), []) if claims else None,
    )
