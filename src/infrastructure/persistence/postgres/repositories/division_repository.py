"""Reading the division tree. Writing it belongs to BookRepository.

`search_titles` uses `division_tsv`, a GIN index that has existed since the
refactor and that no retrieval strategy ever queried. Chapter titles are a
cheap, precise index of what a book contains — "which chapter is about X" is a
different question from "which passage says X", and this answers it without a
vector.

`title_tsv` is built (in `BookRepository._save_divisions`) with the book's own
`fts_config` — a book's language decides whether its titles are stemmed as
English, Portuguese, and so on. The query side has to use the same regconfig
per row or `websearch_to_tsquery` tokenises against a dictionary the stored
tsvector was never built with (an English title minus its stopwords will not
match an unstemmed 'simple' query). `division` has no stored `fts_config`
column of its own — unlike `fragment`, which does — so the config is derived
here, per row, via a `main_language` CTE that joins the book's first
`book_language` row to the `language` table's own `fts_config`. A per-row SQL
join rather than a Python-side lookup because this search can span every book
at once (no `book_id` filter), where a single lookup ahead of the query would
only be correct for one language.
"""
from __future__ import annotations

from infrastructure.persistence.postgres.connection import connect


class DivisionRepository:

    def tree(self, book_id: int) -> list[dict]:
        """The whole tree, nested. Depth is free, so recursion is by parent."""
        with connect() as connection:
            rows = connection.execute(
                """
                SELECT path, parent_path, title, label, depth, type, role,
                       voice, fragment_count, paragraph_count, word_count
                  FROM division WHERE book_id = %s ORDER BY "order"
                """,
                (book_id,)).fetchall()

        nodes = {row[0]: {
            "path": row[0], "title": row[2], "label": row[3], "depth": row[4],
            "type": row[5] or "", "role": row[6], "voice": row[7],
            "fragment_count": row[8], "paragraph_count": row[9],
            "word_count": row[10], "children": [],
        } for row in rows}

        roots: list[dict] = []
        for row in rows:
            parent = nodes.get(row[1]) if row[1] else None
            (parent["children"] if parent else roots).append(nodes[row[0]])
        return roots

    def search_titles(self, query: str, limit: int = 20,
                      book_id: int | None = None) -> list[dict]:
        clause, params = "", {"query": query, "limit": limit}
        if book_id is not None:
            clause, params["book_id"] = " AND d.book_id = %(book_id)s", book_id
        with connect() as connection:
            rows = connection.execute(
                f"""
                WITH main_language AS (
                    SELECT DISTINCT ON (bl.book_id) bl.book_id, l.fts_config
                      FROM book_language bl
                      JOIN language l ON l.code = bl.code
                     ORDER BY bl.book_id, bl.position
                )
                SELECT d.book_id, d.path, d.title, b.title,
                       ts_rank(d.title_tsv, websearch_to_tsquery(coalesce(m.fts_config, 'simple')::regconfig, unaccent(%(query)s))) AS rank
                  FROM division d
                  JOIN book b ON b.id = d.book_id
                  LEFT JOIN main_language m ON m.book_id = d.book_id
                 WHERE d.title_tsv @@ websearch_to_tsquery(coalesce(m.fts_config, 'simple')::regconfig, unaccent(%(query)s)){clause}
                 ORDER BY rank DESC LIMIT %(limit)s
                """,
                params).fetchall()
        return [{"book_id": r[0], "path": r[1], "title": r[2],
                 "book_title": r[3], "rank": float(r[4])} for r in rows]

    def stopword_configs(self, query: str, book_id: int | None = None) -> list[str]:
        """The text-search configurations of the books in scope (their main
        language, as `search_titles` reads it) under which `query` is only
        stopwords: it parses to an empty tsquery and can match no title."""
        clause, params = "", {"query": query}
        if book_id is not None:
            clause, params["book_id"] = " WHERE b.id = %(book_id)s", book_id
        with connect() as connection:
            rows = connection.execute(
                f"""
                WITH main_language AS (
                    SELECT DISTINCT ON (bl.book_id) bl.book_id, l.fts_config
                      FROM book_language bl
                      JOIN language l ON l.code = bl.code
                     ORDER BY bl.book_id, bl.position
                ), configs AS (
                    SELECT DISTINCT coalesce(m.fts_config, 'simple') AS cfg
                      FROM book b LEFT JOIN main_language m ON m.book_id = b.id{clause}
                )
                SELECT cfg FROM configs
                 WHERE numnode(websearch_to_tsquery(cfg::regconfig, unaccent(%(query)s))) = 0
                 ORDER BY cfg
                """, params).fetchall()
        return [r[0] for r in rows]
