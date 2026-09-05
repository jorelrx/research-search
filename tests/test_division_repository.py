"""DivisionRepository.search_titles must query with the same regconfig the
title was stored under.

`title_tsv` is built per book (`BookRepository._save_divisions`) with that
book's own language — English titles stemmed as English, Portuguese as
Portuguese. The query side used to hardcode `'simple'` on both sides of the
comparison, so a query for "of the soul" against a title stored as English
FTS (which drops "of" and "the" as stopwords before indexing) would not
match. This only checks the SQL shape — the actual stemming behaviour needs a
real Postgres and is not exercised by this fake.
"""
from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from infrastructure.persistence.postgres.repositories.division_repository import (
    DivisionRepository,
)


@pytest.fixture
def fake_postgres(monkeypatch):
    """Feeds one canned row batch and records the SQL text and params seen."""
    def install(rows: list[tuple]):
        seen: list[tuple[str, dict]] = []

        def execute(sql, params=None):
            seen.append((sql, params))
            return SimpleNamespace(fetchall=lambda: rows)

        @contextmanager
        def fake_connect():
            yield SimpleNamespace(execute=execute)

        monkeypatch.setattr(
            "infrastructure.persistence.postgres.repositories.division_repository.connect",
            fake_connect,
        )
        return seen
    return install


def test_the_query_side_no_longer_hardcodes_simple(fake_postgres) -> None:
    """'simple' is still a legitimate fallback inside the per-row CASE for an
    unmapped language — what must be gone is the bare literal that ignored
    the book's language entirely."""
    seen = fake_postgres([])

    DivisionRepository().search_titles("of the soul")

    sql, _ = seen[0]
    assert "websearch_to_tsquery('simple'" not in sql


def test_the_regconfig_is_derived_from_the_joined_book_language(fake_postgres) -> None:
    seen = fake_postgres([])

    DivisionRepository().search_titles("of the soul")

    sql, _ = seen[0]
    assert "book_language" in sql
    assert "JOIN language" in sql
    assert "::regconfig" in sql


def test_both_sides_of_the_comparison_use_the_same_config_expression(fake_postgres) -> None:
    """ts_rank and the @@ match must agree on regconfig, or a title that
    matches still ranks as if it did not (or vice versa)."""
    seen = fake_postgres([])

    DivisionRepository().search_titles("of the soul")

    sql, _ = seen[0]
    rank_config = sql.split("ts_rank(d.title_tsv,")[1].split("websearch_to_tsquery(")[1]
    match_config = sql.split("d.title_tsv @@ websearch_to_tsquery(")[1]
    assert rank_config[:60] == match_config[:60]


def test_book_id_filter_and_params_survive_the_change(fake_postgres) -> None:
    seen = fake_postgres([])

    DivisionRepository().search_titles("of the soul", limit=5, book_id=2680)

    sql, params = seen[0]
    assert "d.book_id = %(book_id)s" in sql
    assert params == {"query": "of the soul", "limit": 5, "book_id": 2680}


def test_rows_are_still_shaped_the_same(fake_postgres) -> None:
    fake_postgres([(2680, "2", "Of the Soul", "Meditations", 0.6)])

    found = DivisionRepository().search_titles("of the soul")

    assert found == [{"book_id": 2680, "path": "2", "title": "Of the Soul",
                       "book_title": "Meditations", "rank": 0.6}]


def test_the_tree_projection_carries_no_provenance() -> None:
    import inspect

    from infrastructure.persistence.postgres.repositories import division_repository

    source = inspect.getsource(division_repository.DivisionRepository.tree)
    assert "synthetic" not in source
    assert "confidence" not in source
    assert "paragraph_count" in source


def test_no_generated_case_for_the_fts_dictionary() -> None:
    """`language` is a table now; a JOIN beats a CASE built in Python."""
    import inspect

    from infrastructure.persistence.postgres.repositories import division_repository

    source = inspect.getsource(division_repository)
    assert "fts_config_case_sql" not in source
    assert "b.languages[1]" not in source


def test_settings_no_longer_holds_a_dictionary_map() -> None:
    import infrastructure.config.settings as module
    assert not hasattr(module, "_DICTIONARIES")
    assert not hasattr(module, "fts_config_case_sql")
    assert not hasattr(module, "fts_config_for")
