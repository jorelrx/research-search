"""The annotation tables are additive: new tables, no change to schema_version."""
from __future__ import annotations

import re
from pathlib import Path

SCHEMA = (Path(__file__).resolve().parents[1]
          / "src/infrastructure/persistence/postgres/schema.sql").read_text(encoding="utf-8")

TABLES = ("claim_stance", "claim_speaker", "annotation_status", "annotation_run",
          "fragment_annotation", "concept", "concept_alias", "fragment_concept",
          "claim", "claim_concept")


def test_schema_declares_the_annotation_tables() -> None:
    for table in TABLES:
        assert f"CREATE TABLE IF NOT EXISTS {table} " in SCHEMA \
            or f"CREATE TABLE IF NOT EXISTS {table}(" in SCHEMA, table
    for value in ("asserts", "rejects", "reports", "hypothesis", "reductio", "example",
                  "author", "editor", "translator", "quoted", "character",
                  "running", "completed", "partial", "failed", "cancelled",
                  "annotate", "annotate_backfill"):
        assert f"('{value}')" in SCHEMA or f"'{value}')" in SCHEMA or f"('{value}'" in SCHEMA, value
    assert re.search(r"INSERT INTO schema_version \(version\) VALUES \('5\.0'\)", SCHEMA)
