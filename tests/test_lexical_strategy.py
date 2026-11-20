"""LexicalStrategy: literal matching that neither dense nor sparse can express.

Measured on 2026-07-31: "Off with her head" has four fragments containing the
exact phrase, yet they landed in positions 4-6. BGE-M3's sparse weights give
stopwords ~0, so the query degenerates to `head`; Postgres' own `english` FTS
drops the same stopwords before the phrase operator. Only a literal match
finds them.
"""
from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from domain.retrieval.filters import Filters
from domain.retrieval.query import Query
from infrastructure.persistence.postgres.repositories import lexical_strategy


@pytest.fixture
def fake_postgres(monkeypatch):
    """Feeds canned rows to the strategy, one batch per execute() call."""
    def install(*batches: list[tuple]) -> list[str]:
        pending = list(batches)
        seen_sql: list[str] = []

        def execute(sql, params=None):
            seen_sql.append(sql)
            rows = pending.pop(0) if pending and "set_config" not in sql else []
            return SimpleNamespace(fetchall=lambda: rows)

        @contextmanager
        def fake_connect():
            yield SimpleNamespace(execute=execute)

        monkeypatch.setattr(lexical_strategy, "connect", fake_connect)
        return seen_sql
    return install


def test_the_database_has_a_statement_timeout(fake_postgres):
    seen_sql = fake_postgres([], [])
    _run("a phrase")
    assert "statement_timeout" in seen_sql[0]


def _run(question: str, limit: int = 10):
    return lexical_strategy.LexicalStrategy().execute(
        Query(text=question), Filters(), limit)


def test_phrase_hits_outrank_term_hits(fake_postgres):
    fake_postgres(
        [(11, "9.f2")],                                  # literal phrase
        [(11, "3.f5", 0.9), (11, "9.f2", 0.2)],          # full-text terms
    )

    found = _run("Off with her head")

    assert [r.path for r in found] == ["9.f2", "3.f5"]


def test_fragment_matched_twice_appears_once(fake_postgres):
    fake_postgres([(11, "9.f2")], [(11, "9.f2", 0.9)])

    assert [r.path for r in _run("Off with her head")] == ["9.f2"]


def test_falls_back_to_terms_when_nothing_matches_literally(fake_postgres):
    fake_postgres([], [(1656, "3.f4", 0.7)])

    assert [r.path for r in _run("corrupting the youth")] == ["3.f4"]


def test_results_are_capped_at_the_limit(fake_postgres):
    fake_postgres(
        [(11, "1.f1"), (11, "1.f2")],
        [(11, "2.f1", 0.5), (11, "2.f2", 0.4)],
    )

    assert len(_run("Off with her head", limit=3)) == 3


def test_every_result_is_labelled_lexical(fake_postgres):
    fake_postgres([(11, "9.f2")], [])

    assert {r.strategy for r in _run("Off with her head")} == {"lexical"}


def test_the_term_query_is_normalised_the_way_the_index_was(fake_postgres):
    """`fragment.tsv` is built as `to_tsvector(config, unaccent(text))`.

    Asking `websearch_to_tsquery(config, question)` without the same
    `unaccent` puts the two sides in different alphabets: `coração` becomes
    the lexeme `coraçã` while the corpus stored `coraca`, so a word present in
    62 fragments matches none. Every accented Portuguese term was silently
    unmatchable until the query was normalised too.
    """
    seen_sql = fake_postgres([], [])

    _run("o coração da história")

    term_sql = " ".join(seen_sql[-1].split())
    assert "websearch_to_tsquery(fts_config::regconfig, unaccent(" in term_sql


# --- phrase patterns (pure) -------------------------------------------------

def test_typed_apostrophe_also_looks_for_the_typographic_one():
    assert lexical_strategy.phrase_patterns("I'm sure") == [
        "%I'm sure%", "%I’m sure%"]


def test_plain_phrase_needs_a_single_pattern():
    assert lexical_strategy.phrase_patterns("Off with her head") == [
        "%Off with her head%"]


def test_surrounding_quotes_are_not_part_of_the_phrase():
    assert lexical_strategy.phrase_patterns('"the unexamined life"') == [
        "%the unexamined life%"]


def test_a_long_question_is_prose_not_a_phrase():
    question = ("why did the oracle at Delphi say that no one alive "
                "was wiser than Socrates")

    assert lexical_strategy.phrase_patterns(question) == []


def test_an_explicitly_quoted_long_phrase_stays_a_phrase():
    question = '"and that the unexamined life is not worth living, you are still less"'

    assert lexical_strategy.phrase_patterns(question) != []
