"""Vocabulary as StrEnum, and no parser provenance on the persisted shapes."""
from __future__ import annotations

import json

from domain.chunking.fragment import Fragment
from domain.documents.book import Book
from domain.documents.division import Division
from domain.jobs.job import Job, JobKind, JobState


def test_job_state_is_a_str_enum() -> None:
    assert JobState.RUNNING == "running"
    assert isinstance(JobState.RUNNING, str)
    assert json.dumps({"state": JobState.RUNNING}) == '{"state": "running"}'


def test_job_kind_is_a_str_enum() -> None:
    assert JobKind.INGEST == "ingest"
    assert isinstance(JobKind.INGEST, str)


def test_terminal_still_answers_finished() -> None:
    assert Job(id="x", kind=JobKind.INGEST, state=JobState.FAILED).finished()
    assert not Job(id="x", kind=JobKind.INGEST, state=JobState.RUNNING).finished()


def test_ingestion_stage_is_a_str_enum() -> None:
    from domain.ingestion.ingestion_stage import IngestionStage, IngestionStatus
    assert IngestionStage.COMPLETED == "completed"
    assert IngestionStatus.OK == "ok"
    assert isinstance(IngestionStage.COMPLETED, str)


def test_book_carries_the_gutendex_scalars() -> None:
    book = Book(id=1497, work_key="the-republic|plato", title="The Republic",
                media_type="Text", download_count=18829, copyright=False,
                rights="public domain", raw_title="The Republic")
    assert book.media_type == "Text"
    assert book.download_count == 18829
    assert book.copyright is False


def test_book_no_longer_carries_parser_provenance() -> None:
    book = Book(id=1, work_key="k", title="t")
    for gone in ("strategy", "confidence", "coverage", "warnings"):
        assert not hasattr(book, gone), f"Book still carries {gone}"


def test_book_no_longer_carries_the_collections() -> None:
    """subjects and languages are tables now; they come by join, not on the row."""
    book = Book(id=1, work_key="k", title="t")
    assert not hasattr(book, "subjects")
    assert not hasattr(book, "languages")


def test_division_no_longer_carries_parser_provenance() -> None:
    division = Division(path="1")
    for gone in ("origin", "synthetic", "confidence", "confirmed_by_toc"):
        assert not hasattr(division, gone), f"Division still carries {gone}"


def test_fragment_no_longer_carries_parser_provenance() -> None:
    fragment = Fragment(book_id=1, path="1.f1", work_key="k", global_order=0, text="t")
    assert not hasattr(fragment, "confidence")
    assert not hasattr(fragment, "synthetic_division")
