"""Reading the division tree. Writing it belongs to BookRepository.

`search_titles` uses `division_tsv`, a GIN index that has existed since the
refactor and that no retrieval strategy ever queried. Chapter titles are a
cheap, precise index of what a book contains — "which chapter is about X" is a
different question from "which passage says X", and this answers it without a
vector.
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
                       voice, synthetic, confidence, fragment_count, word_count
                  FROM division WHERE book_id = %s ORDER BY "order"
                """,
                (book_id,)).fetchall()

        nodes = {row[0]: {
            "path": row[0], "title": row[2], "label": row[3], "depth": row[4],
            "type": row[5], "role": row[6], "voice": row[7],
            "synthetic": row[8], "confidence": row[9],
            "fragment_count": row[10], "word_count": row[11], "children": [],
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
                SELECT d.book_id, d.path, d.title, b.title,
                       ts_rank(d.title_tsv,
                               websearch_to_tsquery('simple', unaccent(%(query)s))) AS rank
                  FROM division d JOIN book b ON b.id = d.book_id
                 WHERE d.title_tsv @@ websearch_to_tsquery('simple',
                                                           unaccent(%(query)s)){clause}
                 ORDER BY rank DESC LIMIT %(limit)s
                """,
                params).fetchall()
        return [{"book_id": r[0], "path": r[1], "title": r[2],
                 "book_title": r[3], "rank": float(r[4])} for r in rows]
