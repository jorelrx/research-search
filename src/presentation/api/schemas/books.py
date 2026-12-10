"""Catalogue shapes. Deliberately flat: an agent pasting these into a draft
wants title, author and a citable path, not a nested object graph."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from presentation.api.schemas.concepts import ClaimOut


class BookSummary(BaseModel):
    id: int
    title: str
    authors: list[str] = []
    languages: list[str] = []
    subjects: list[str] = []
    fragments: int | None = None
    stage: str = ""
    dense: str = Field(default="", description="ok, DEAD, or n/total sampled.")
    mind_phase: str | None = Field(
        default=None, description="pending, annotated, related or projected; null "
                                  "when the book has no mind row.")


class BookListOut(BaseModel):
    total: int
    books: list[BookSummary]


class BookDetail(BookSummary):
    subtitle: str = ""
    publication_year: int | None = None
    url: str = ""
    editors: list[str] = []
    shelves: list[str] = []
    summaries: list[str] = []
    formats: dict[str, str] = {}


class DivisionOut(BaseModel):
    path: str
    title: str
    label: str = ""
    depth: int
    type: str = ""
    role: str = ""
    voice: str = ""
    fragment_count: int
    word_count: int
    paragraph_count: int = 0
    children: list["DivisionOut"] = []


class DivisionTreeOut(BaseModel):
    book_id: int
    divisions: list[DivisionOut]


class FragmentOut(BaseModel):
    book_id: int
    path: str
    breadcrumb: str
    text: str
    role: str
    voice: str
    language: str
    word_count: int
    anchor: str = ""
    indexable: bool = Field(default=True, description="False for a fragment kept "
                                                      "out of the search index (a title, "
                                                      "an epigraph); only listed by "
                                                      "`/fragments?division=`.")
    neighbours: list[str] | None = None
    claims: list[ClaimOut] | None = Field(
        default=None, description="The claims anchored in this fragment. Only with "
                                  "claims=true on the citation route: [] when it was "
                                  "not annotated, null when not asked for.")


class FragmentPageOut(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[FragmentOut]


class BookMatch(BaseModel):
    book_id: int
    title: str
    subtitle: str = ""
    authors: list[str] = []
    languages: list[str] = []
    subjects: list[str] = Field(
        default=[], description="Why it matched: this endpoint scores the "
                                "catalogue entry, not the book's text.")
    score: float
    url: str = ""


class BookSearchOut(BaseModel):
    query: str
    books: list[BookMatch] = []


class DivisionMatch(BaseModel):
    book_id: int
    book_title: str
    path: str
    title: str
    rank: float


class DivisionSearchOut(BaseModel):
    query: str
    divisions: list[DivisionMatch] = []
    warnings: list[str] = Field(default=[], description="Non-empty when the query "
                                "is only stopwords in some languages of the books "
                                "searched: titles in those languages cannot match it.")


class CandidateOut(BaseModel):
    """A Gutendex result — outside the acervo until someone ingests it."""
    id: int
    title: str
    authors: list[str] = []
    languages: list[str] = []
    subjects: list[str] = []
    download_count: int | None = None
    ingested: bool = False


class FrontOut(BaseModel):
    """What one Gutendex front answered beyond the rows themselves.

    `count` is everything it has for the term, `next` the page after the one
    served. Together they replace the old `limit`: the caller sees how deep
    the catalogue goes without a second request being made on its behalf.
    """
    count: int = 0
    next: str | None = None


class DiscoverOut(BaseModel):
    query: str
    candidates: list[CandidateOut] = []
    fronts: dict[str, FrontOut] = {}


class ParseOut(BaseModel):
    book_id: int
    title: str
    strategy: str
    confidence: float
    coverage: float
    warnings: list[str] = []
    divisions: list[DivisionOut] = []


class ProcessIngestionOut(BaseModel):
    job_id: str
    state: str
    stages: list[str] = []
    stage: str = ""
    error: str = ""
    finished_at: datetime | None = None


class ProcessMindOut(BaseModel):
    phase: str
    updated_at: datetime | None = None


class ProcessAnnotationOut(BaseModel):
    eligible: int = Field(description="Fragments `AnnotateBook` would annotate.")
    ok: int
    error: int
    pending: int = Field(description="Eligible and not annotated `ok` under the "
                                     "current prompt version.")


class ProcessRelationsOut(BaseModel):
    pairs: int
    ok: int
    failed: int


class ProcessAnalysisOut(BaseModel):
    gap_id: int
    analysis_id: int
    stage: str
    created_at: datetime


class BookProcessOut(BaseModel):
    book_id: int
    ingestion: ProcessIngestionOut | None = Field(
        None, description="The newest `ingest` job of the book.")
    mind: ProcessMindOut | None = None
    annotation: ProcessAnnotationOut
    relations: ProcessRelationsOut
    analyses: list[ProcessAnalysisOut] = Field(
        description="Gap analyses whose books include this one.")
