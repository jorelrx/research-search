"""The gold-set tools' view of the ingested text, over the acervo's own tables."""
from __future__ import annotations

# `evaluate.py` decides what counts as a hit; the same normalisation has to
# decide what counts as present, or the verifier and the harness disagree.
_CURLY = "’‘“”"
_STRAIGHT = "''\"\""



class PostgresGoldCorpus:
    """Implements GoldCorpus over the acervo's own tables."""

    def books(self) -> set[int]:
        return {row[0] for row in self._query("select id from book")}

    def books_containing(self, text: str) -> set[int]:
        # `position` rather than ILIKE: the gold set may contain % or _, and
        # escaping them is a bug waiting to happen.
        rows = self._query(
            """
            select distinct book_id from fragment
            where indexable
              and position(lower(translate(%(needle)s, %(curly)s, %(straight)s))
                           in lower(translate(text, %(curly)s, %(straight)s))) > 0
            """,
            {"needle": text, "curly": _CURLY, "straight": _STRAIGHT},
        )
        return {row[0] for row in rows}

    def lexeme_count(self, text: str, fts_config: str) -> int:
        """How many lexemes survive the dictionary — the stopword measure.

        `LexicalStrategy` searches `tsv`, built as
        `to_tsvector(fts_config, unaccent(text))`. Asking the same question of a
        candidate phrase says how much of it that half of the search can even
        see: "If it be not fitting, do it not" keeps one lexeme out of eight
        words, which is what makes it a `phrase_stopword`.
        """
        rows = self._query(
            """
            select coalesce(array_length(tsvector_to_array(
                       to_tsvector(%(cfg)s::regconfig, unaccent(%(text)s))), 1), 0)
            """,
            {"cfg": fts_config, "text": text},
        )
        return int(rows[0][0])

    def divisions_titled(self, book_id: int, title: str) -> int:
        rows = self._query(
            """
            select count(*) from division
            where book_id = %(book)s
              and lower(translate(title, %(curly)s, %(straight)s))
                = lower(translate(%(title)s, %(curly)s, %(straight)s))
            """,
            {"book": book_id, "title": title,
             "curly": _CURLY, "straight": _STRAIGHT},
        )
        return int(rows[0][0])

    def missing_paths(self, keys: list[str]) -> list[str]:
        if not keys:
            return []
        # Compared as the composed key: Postgres rejects a tuple-valued ANY()
        # with "input of anonymous composite types is not implemented".
        rows = self._query(
            """
            select book_id || ':' || path from fragment
            where indexable and (book_id || ':' || path) = ANY(%(keys)s)
            """,
            {"keys": list(keys)},
        )
        present = {row[0] for row in rows}
        return [key for key in keys if key not in present]

    @staticmethod
    def _query(sql: str, params: dict | None = None) -> list[tuple]:
        from infrastructure.persistence.postgres.connection import connect

        with connect() as connection, connection.cursor() as cursor:
            cursor.execute(sql, params or {})
            return cursor.fetchall()
