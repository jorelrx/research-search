"""The stage labels are a contract: the job record, the SSE stream and the
rich panel all read them, and the numbering lives in exactly one place per
use case."""
from __future__ import annotations

from application.ingestion.ingest_book import _STAGE_LABELS as INGEST_LABELS
from application.vector_store.reindex_book import _STAGE_LABELS as REINDEX_LABELS


def test_ingestion_has_seven_stages_ending_in_the_annotation() -> None:
    assert len(INGEST_LABELS) == 7
    assert INGEST_LABELS[0].startswith("1/7")
    assert INGEST_LABELS[4] == "5/7 book vector"
    assert INGEST_LABELS[5] == "6/7 graph"
    assert INGEST_LABELS[6] == "7/7 annotate"


def test_reindex_has_three_stages_ending_in_the_book_vector() -> None:
    assert len(REINDEX_LABELS) == 3
    assert REINDEX_LABELS[0].startswith("1/3")
    assert REINDEX_LABELS[2] == "3/3 book vector"


def test_every_ingestion_label_is_numbered_out_of_seven() -> None:
    for index, label in enumerate(INGEST_LABELS, start=1):
        assert label.startswith(f"{index}/7"), label
