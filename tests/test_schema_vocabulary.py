"""schema.sql must seed every value the code can produce.

The vocabulary lives in Postgres now (spec §3, decision 4), so a role the
parser classifies but the schema never seeds fails at a foreign key during
ingestion — after the reset, when it is most expensive to discover.
"""
from __future__ import annotations

import re
from pathlib import Path

SCHEMA = (Path(__file__).resolve().parents[1]
          / "src/infrastructure/persistence/postgres/schema.sql").read_text(encoding="utf-8")


def _seeded(table: str) -> set[str]:
    """First column of every VALUES tuple inserted into `table`."""
    block = re.search(rf"INSERT INTO {table}\b.*?;", SCHEMA, re.DOTALL | re.IGNORECASE)
    assert block, f"no INSERT INTO {table} found in schema.sql"
    return set(re.findall(r"\(\s*'([^']+)'", block.group(0)))


def test_every_role_the_parser_produces_is_seeded() -> None:
    from domain.parsing.label_rules import ROLES, EPUB_TYPE_TO_ROLE
    produced = {role for role, _position, _regex in ROLES}
    produced |= set(EPUB_TYPE_TO_ROLE.values())
    produced |= {"content", "title_page", "colophon"}   # forced elsewhere in the pipeline
    assert produced <= _seeded("division_role"), produced - _seeded("division_role")


def test_every_division_type_the_parser_produces_is_seeded() -> None:
    from domain.parsing.label_rules import TYPE_BY_WORD
    assert set(TYPE_BY_WORD.values()) <= _seeded("division_type")


def test_voices_are_seeded() -> None:
    assert {"author", "translator", "editor", "unknown"} <= _seeded("voice")


def test_fragment_types_are_seeded() -> None:
    """The values Paragraph.type documents, plus the chunker's default."""
    assert {"paragraph", "text", "quote", "verse", "pre", "list", "table"} <= _seeded("fragment_type")


def test_mark_types_are_seeded() -> None:
    assert {"note", "page", "sidenote"} <= _seeded("mark_type")


def test_job_vocabulary_matches_the_domain() -> None:
    from domain.jobs.job import JobKind, JobState
    kinds = {JobKind.INGEST, JobKind.REINDEX, JobKind.BACKFILL}
    states = {JobState.QUEUED, JobState.RUNNING, JobState.COMPLETED,
              JobState.FAILED, JobState.CANCELLED}
    assert {str(k) for k in kinds} <= _seeded("job_kind")
    assert {str(s) for s in states} <= _seeded("job_state")


def test_ingestion_vocabulary_matches_the_domain() -> None:
    from domain.ingestion import ingestion_stage as stage
    assert {str(stage.TEXT), str(stage.VECTORS), str(stage.COMPLETED)} <= _seeded("ingestion_stage")
    assert {str(stage.OK), str(stage.ERROR)} <= _seeded("ingestion_status")


def test_contributions_and_shelf_kinds_are_seeded() -> None:
    assert {"author", "translator", "editor"} <= _seeded("contribution")
    assert {"category", "named"} <= _seeded("shelf_kind")


def test_the_six_fts_languages_are_seeded() -> None:
    assert {"pt", "en", "es", "fr", "de", "it"} <= _seeded("language")


def test_schema_version_is_five() -> None:
    assert "'5.0'" in SCHEMA


def test_the_removed_columns_are_gone() -> None:
    """Parser provenance is not persisted (spec §5)."""
    # Check book table
    book = re.search(r"CREATE TABLE IF NOT EXISTS book \((.*?)\n\);", SCHEMA, re.DOTALL)
    assert book
    for column in ("strategy", "coverage", "warnings", "subjects TEXT[]", "languages TEXT[]", "confidence"):
        assert column not in book.group(1), f"book still declares {column}"

    # Check division table
    division = re.search(r"CREATE TABLE IF NOT EXISTS division \((.*?)\n\);", SCHEMA, re.DOTALL)
    assert division
    for column in ("origin", "synthetic", "confidence"):
        assert column not in division.group(1), f"division still declares {column}"

    # Check fragment table
    fragment = re.search(r"CREATE TABLE IF NOT EXISTS fragment \((.*?)\n\);", SCHEMA, re.DOTALL)
    assert fragment
    for column in ("confidence",):
        assert column not in fragment.group(1), f"fragment still declares {column}"

    # Check whole schema
    assert "synthetic_division" not in SCHEMA
    assert '"references"' not in SCHEMA


def test_the_structural_foreign_keys_exist() -> None:
    assert "FOREIGN KEY (book_id, division_path)" in SCHEMA
    assert "FOREIGN KEY (book_id, parent_path)" in SCHEMA
