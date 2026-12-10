"""Offline checks on the growth tables in schema.sql."""
import dataclasses
import re
from pathlib import Path

from domain.growth.diary import EVENT_KINDS
from domain.growth.improvements import IMPROVEMENT_KINDS, IMPROVEMENT_STATUSES
from domain.growth.records import (
    ATTEMPT_STATES, BOOK_ORIGINS, FEEDBACK_VERDICTS, GAP_DIAGNOSES, GAP_ORIGINS, GAP_STATES,
    LLM_ROLES, MIND_PHASES, PASSAGE_VERDICTS, SEARCH_ORIGINS, SEARCH_VERDICTS,
)
from domain.growth.settings import GrowthSettings
from domain.retrieval.search_config import CONFIG_ORIGINS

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


def _table(sql, name):
    return re.search(rf"CREATE TABLE IF NOT EXISTS {name} \((.*?)\n\);", sql, re.S).group(1)


def test_a_passage_is_named_by_book_and_path_in_judgements_and_feedback():
    sql = SCHEMA.read_text(encoding="utf-8")
    judged = _table(sql, "search_judgement_passage")
    assert "book_id" in judged and "PRIMARY KEY (judgement_id, book_id, path)" in judged
    pointed = _table(sql, "search_feedback_passage")
    assert "book_id" in pointed and "PRIMARY KEY (feedback_id, book_id, path)" in pointed
    assert "search_feedback_path" not in sql


def test_phase_two_vocabularies_are_seeded_with_the_domain_values():
    sql = SCHEMA.read_text(encoding="utf-8")
    for table, values in [("gap_origin", GAP_ORIGINS), ("gap_diagnosis", GAP_DIAGNOSES),
                          ("book_origin", BOOK_ORIGINS), ("attempt_state", ATTEMPT_STATES),
                          ("mind_phase", MIND_PHASES), ("llm_role", LLM_ROLES),
                          ("search_origin", SEARCH_ORIGINS)]:
        insert = re.search(rf"INSERT INTO {table} .*?;", sql, re.S).group(0)
        assert all(f"'{v}'" in insert for v in values), table
    assert "'growth_followup'" in sql and "'growth_mind'" in sql


def test_every_growth_setting_has_a_column():
    sql = SCHEMA.read_text(encoding="utf-8")
    for f in dataclasses.fields(GrowthSettings):
        assert re.search(rf"\b{f.name}\b\s+(TEXT|INTEGER|REAL|BOOLEAN)", sql), f.name


def test_phase_three_schema():
    sql = SCHEMA.read_text(encoding="utf-8")
    insert = re.search(r"INSERT INTO search_config_origin .*?;", sql, re.S).group(0)
    assert all(f"'{v}'" in insert for v in CONFIG_ORIGINS)
    table = _table(sql, "search_config")
    assert "REFERENCES search_config_origin(origin)" in table and "measures" in table
    assert "search_config_one_active" in sql and "WHERE active" in sql
    assert re.search(r"ALTER TABLE search_log ADD COLUMN IF NOT EXISTS config_version INTEGER", sql)
    assert re.search(r"ALTER TABLE gap ADD COLUMN IF NOT EXISTS tune_attempts INTEGER", sql)
    assert "'tune_search'" in sql


def test_phase_four_schema():
    sql = SCHEMA.read_text(encoding="utf-8")
    for table, values in [("growth_event_kind", EVENT_KINDS), ("improvement_kind", IMPROVEMENT_KINDS),
                          ("improvement_status", IMPROVEMENT_STATUSES), ("llm_role", LLM_ROLES)]:
        insert = re.search(rf"INSERT INTO {table} .*?;", sql, re.S).group(0)
        assert all(f"'{v}'" in insert for v in values), table
    assert "REFERENCES growth_event_kind(kind)" in _table(sql, "growth_event")
    improvement = _table(sql, "improvement")
    assert "REFERENCES improvement_kind(kind)" in improvement and "REFERENCES improvement_status(status)" in improvement
    assert "improvement_one_per_gap" in sql and "improvement_one_per_book_kind" in sql
    assert ("ALTER TABLE improvement ADD COLUMN IF NOT EXISTS draft_failures INTEGER"
            " NOT NULL DEFAULT 0") in sql
    assert "ALTER TABLE growth_book ALTER COLUMN completed_day DROP NOT NULL" in sql
    assert re.search(r"ALTER TABLE growth_book ADD COLUMN IF NOT EXISTS inherited_from TEXT", sql)


def test_inherit_books_is_a_job_kind():
    assert "'inherit_books'" in SCHEMA.read_text(encoding="utf-8")


def test_every_book_has_one_mind_row():
    """`book_mind` is the one source of the mind phase, for every book; the
    phase is the `mind_phase` vocabulary and the row goes with its book."""
    sql = SCHEMA.read_text(encoding="utf-8")
    table = _table(sql, "book_mind")
    assert "book_id" in table and "PRIMARY KEY REFERENCES book(id) ON DELETE CASCADE" in table
    assert "REFERENCES mind_phase(phase)" in table and "updated_at" in table
    assert ("ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS mind_max_minutes INTEGER"
            " NOT NULL DEFAULT 240") in sql


def test_the_gap_analysis_tables():
    """One row per analysis of a gap, one per (analysis, question, path);
    no foreign key to `gap`: the analysis outlives the gap, like the diary."""
    from domain.growth.analysis import STAGES

    sql = SCHEMA.read_text(encoding="utf-8")
    insert = re.search(r"INSERT INTO analysis_stage .*?;", sql, re.S).group(0)
    assert all(f"'{v}'" in insert for v in STAGES)
    analysis = " ".join(_table(sql, "gap_analysis").split())
    assert "REFERENCES analysis_stage(stage)" in analysis and "fingerprint" in analysis
    assert "REFERENCES gap" not in analysis and "config_version INTEGER" in analysis
    rows = _table(sql, "gap_analysis_path")
    assert "REFERENCES gap_analysis(id) ON DELETE CASCADE" in rows
    assert "PRIMARY KEY (analysis_id, question_norm, path)" in rows
    for column in ("rank INTEGER", "unknown BOOLEAN", "unavailable BOOLEAN",
                   "deep_rank INTEGER", "empty BOOLEAN",
                   "took_ms INTEGER", "top JSONB", "causes JSONB"):
        assert column in " ".join(rows.split()), column
    assert "gap_analysis_gap" in sql
