"""Catalogue shapes. Deliberately flat: an agent pasting these into a draft
wants title, author and a citable path, not a nested object graph."""
from __future__ import annotations

from pydantic import BaseModel, Field


class BookSummary(BaseModel):
    id: int
    title: str
    authors: list[str] = []
    languages: list[str] = []
    subjects: list[str] = []
    fragments: int | None = None
    stage: str = ""
    dense: str = Field(default="", description="ok, DEAD, or n/total sampled.")


class BookListOut(BaseModel):
    total: int
    books: list[BookSummary]


class BookDetail(BookSummary):
    subtitle: str = ""
    publication_year: int | None = None
    coverage: float | None = None
    parse_strategy: str = ""
    confidence: float | None = None
    warnings: list[str] = []
    url: str = ""


class DivisionOut(BaseModel):
    path: str
    title: str
    label: str = ""
    depth: int
    type: str = ""
    role: str = ""
    voice: str = ""
    synthetic: bool = False
    confidence: float | None = None
    fragment_count: int
    word_count: int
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
    neighbours: list[str] | None = None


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


class CandidateOut(BaseModel):
    """A Gutendex result — outside the acervo until someone ingests it."""
    id: int
    title: str
    authors: list[str] = []
    languages: list[str] = []
    subjects: list[str] = []
    download_count: int | None = None
    ingested: bool = False


class DiscoverOut(BaseModel):
    query: str
    candidates: list[CandidateOut] = []


class ParseOut(BaseModel):
    book_id: int
    title: str
    strategy: str
    confidence: float
    coverage: float
    warnings: list[str] = []
    divisions: list[DivisionOut] = []
