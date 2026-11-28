"""Offline checks on the growth tables in schema.sql."""
import re
from pathlib import Path

from domain.growth.records import (
    FEEDBACK_VERDICTS, GAP_STATES, PASSAGE_VERDICTS, SEARCH_ORIGINS, SEARCH_VERDICTS,
)

SCHEMA = Path(__file__).resolve().parents[1] / "src/infrastructure/persistence/postgres/schema.sql"


def test_growth_vocabularies_are_seeded_with_the_domain_values():
    sql = SCHEMA.read_text(encoding="utf-8")
    for table, values in [("feedback_verdict", FEEDBACK_VERDICTS), ("search_verdict", SEARCH_VERDICTS),
                          ("passage_verdict", PASSAGE_VERDICTS), ("search_origin", SEARCH_ORIGINS),
                          ("gap_state", GAP_STATES)]:
        insert = re.search(rf"INSERT INTO {table} .*?;", sql, re.S).group(0)
        assert all(f"'{v}'" in insert for v in values)
    assert "'growth_cycle'" in sql
    assert "INSERT INTO schema_version (version) VALUES ('5.0')" in sql
