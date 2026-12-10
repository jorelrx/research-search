"""What the pipeline has done to one book, beyond the ingest job: its mind
phase, how many fragments are annotated, how many pairs were related.

Read only. `annotation` uses the eligibility rule of `AnnotateBook` (indexable,
`word_count >= min_words`, role in `ANNOTATED_ROLES`) and the annotation rows
of the prompt version asked for.
"""
from __future__ import annotations

from domain.annotation.drafts import ANNOTATED_ROLES
from infrastructure.persistence.postgres.connection import connect


class BookProcessRepository:
    def mind(self, book_id: int) -> dict | None:
        with connect() as connection:
            row = connection.execute(
                "SELECT phase, updated_at FROM book_mind WHERE book_id = %s",
                (book_id,)).fetchone()
        return {"phase": row[0], "updated_at": row[1]} if row else None

    def annotation(self, book_id: int, prompt_version: str, min_words: int) -> dict:
        """`eligible`, `ok`, `error` (eligible fragments annotated under the
        prompt version, by status) and `pending` (eligible, no row at all or
        a row of another version)."""
        with connect() as connection:
            row = connection.execute(
                "SELECT count(*),"
                " count(*) FILTER (WHERE a.status = 'ok'),"
                " count(*) FILTER (WHERE a.status = 'error')"
                " FROM fragment f"
                " LEFT JOIN fragment_annotation a ON a.book_id = f.book_id"
                "  AND a.path = f.path AND a.prompt_version = %s"
                " WHERE f.book_id = %s AND f.indexable AND f.word_count >= %s"
                " AND f.role = ANY(%s)",
                (prompt_version, book_id, min_words, sorted(ANNOTATED_ROLES))).fetchone()
        eligible, ok, error = int(row[0]), int(row[1]), int(row[2])
        return {"eligible": eligible, "ok": ok, "error": error,
                "pending": eligible - ok - error}

    def relations(self, book_id: int) -> dict:
        """The pairs judged with the book on either side."""
        with connect() as connection:
            row = connection.execute(
                "SELECT count(*), count(*) FILTER (WHERE status = 'ok'),"
                " count(*) FILTER (WHERE status = 'error') FROM relation_pair"
                " WHERE book_a = %s OR book_b = %s", (book_id, book_id)).fetchone()
        return {"pairs": int(row[0]), "ok": int(row[1]), "failed": int(row[2])}
