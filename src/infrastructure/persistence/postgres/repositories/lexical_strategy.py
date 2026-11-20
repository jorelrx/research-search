"""Literal retrieval over Postgres — the match neither vector can express.

Dense retrieval rewards meaning, not wording, and BGE-M3's sparse weights give
stopwords ~0: a question made almost only of function words ("off with her
head") loses every lexical advantage it should have. Postgres' own full-text
search has the same blind spot, since the `english` configuration discards
stopwords before the phrase operator ever runs.

So this strategy asks two questions and ranks the answers in that order:

1. does the fragment contain this exact sequence of characters (`ILIKE`)?
2. does it match the terms (`websearch_to_tsquery` over the `tsv` column,
   ranked by `ts_rank`)?

The full-text half runs under each row's own `fts_config`, so a Portuguese
book is queried as Portuguese and an English one as English.
"""
from __future__ import annotations

from domain.retrieval.filters import Filters
from domain.retrieval.query import Query
from domain.retrieval.result import Result
from infrastructure.config.settings import settings
from infrastructure.persistence.postgres.connection import connect

NAME = "lexical"

# Beyond this, a question is prose describing what the reader wants, not a
# sequence they expect to find printed. Quoting it overrides the judgement.
_MAX_PHRASE_WORDS = 8

_QUOTES = "\"'“”‘’"


def phrase_patterns(question: str) -> list[str]:
    """ILIKE patterns for the literal sequence, or [] if this is not a phrase.

    The corpus prints typographic apostrophes ("I’m"); keyboards produce
    straight ones ("I'm"). Both spellings are searched so the reader does not
    have to know which one Project Gutenberg used.
    """
    stripped = question.strip()
    quoted = len(stripped) > 1 and stripped[0] in _QUOTES and stripped[-1] in _QUOTES
    phrase = stripped.strip(_QUOTES).strip()
    if not phrase:
        return []
    if not quoted and len(phrase.split()) > _MAX_PHRASE_WORDS:
        return []
    patterns = [f"%{phrase}%"]
    typographic = phrase.replace("'", "’")
    if typographic != phrase:
        patterns.append(f"%{typographic}%")
    return patterns


def _restrictions(filters: Filters) -> tuple[str, dict]:
    """Same restrictions the Qdrant strategies apply, as a SQL fragment."""
    clauses: list[str] = []
    params: dict = {}
    if filters.books:
        clauses.append("book_id = ANY(%(books)s)")
        params["books"] = filters.books
    if filters.authors:
        clauses.append("authors && %(authors)s")
        params["authors"] = filters.authors
    for name in ("language", "role", "voice"):
        value = getattr(filters, name)
        if value:
            clauses.append(f"{name} = %({name})s")
            params[name] = value
    return "".join(f" AND {clause}" for clause in clauses), params


class LexicalStrategy:
    """Implements domain.retrieval.strategy.RetrievalStrategy."""

    name = NAME

    def execute(self, query: Query, filters: Filters, limit: int = 60) -> list[Result]:
        where, params = _restrictions(filters)
        with connect() as connection:
            connection.execute(
                "SELECT set_config('statement_timeout', %s, true)",
                (f"{max(1, int(settings().strategy_timeout * 1000))}ms",))
            phrase_rows = self._phrases(connection, query.text, where, params, limit)
            term_rows = self._terms(connection, query.text, where, params, limit)

        found: list[Result] = []
        seen: set[str] = set()
        for book_id, path, score in phrase_rows + term_rows:
            key = f"{book_id}:{path}"
            if key in seen:
                continue
            seen.add(key)
            found.append(Result(book_id=book_id, path=path,
                                score=score, strategy=NAME))
            if len(found) >= limit:
                break
        return found

    def _phrases(self, connection, question: str, where: str, params: dict,
                 limit: int) -> list[tuple[int, str, float]]:
        patterns = phrase_patterns(question)
        if not patterns:
            return []
        rows = connection.execute(
            f"""
            SELECT book_id, path
              FROM fragment
             WHERE indexable AND text ILIKE ANY(%(patterns)s){where}
             ORDER BY book_id, global_order
             LIMIT %(limit)s
            """,
            {**params, "patterns": patterns, "limit": limit},
        ).fetchall()
        # A literal hit is exact by construction — there is nothing to grade,
        # and RRF reads positions anyway. The score only surfaces in --explain.
        return [(row[0], row[1], 1.0) for row in rows]

    def _terms(self, connection, question: str, where: str, params: dict,
               limit: int) -> list[tuple[int, str, float]]:
        # `unaccent` on both sides or neither: `fragment.tsv` was built as
        # `to_tsvector(config, unaccent(text))`, so a query left accented asks
        # for lexemes the index does not contain — `coração` looks for `coraçã`
        # where 62 fragments hold `coraca`, and matches none of them.
        rows = connection.execute(
            f"""
            SELECT book_id, path,
                   ts_rank(tsv, websearch_to_tsquery(fts_config::regconfig,
                                                     unaccent(%(question)s))) AS rank
              FROM fragment
             WHERE indexable
               AND tsv @@ websearch_to_tsquery(fts_config::regconfig,
                                               unaccent(%(question)s))
               {where}
             ORDER BY rank DESC
             LIMIT %(limit)s
            """,
            {**params, "question": question, "limit": limit},
        ).fetchall()
        return [(row[0], row[1], float(row[2])) for row in rows]
