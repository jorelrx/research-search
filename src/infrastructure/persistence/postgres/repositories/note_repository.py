"""Footnote persistence.

A note's call sites are a relation (`note_reference`), not a TEXT[]: the same
paths are foreign keys into `fragment`, which is what makes "which notes does
this passage cite" a join rather than an array scan.
"""
from __future__ import annotations

from infrastructure.persistence.postgres.connection import connect

from domain.documents.note import Note


class NoteRepository:
    """Footnote CRUD operations."""

    def save_many(self, book_id: int, notes: list[Note]) -> None:
        with connect() as connection:
            with connection.cursor() as cursor:
                # note_reference cascades from note, so this clears both.
                cursor.execute("DELETE FROM note WHERE book_id = %s", (book_id,))
                if not notes:
                    return

                # fragment_mark already knows which fragment absorbed each
                # footnote's call site (FragmentRepository.save_many writes it
                # from Fragment.marks, a moment ago in the same stage) — a
                # paragraph path and a fragment path can never be string-equal,
                # so note.references (paragraph paths) can't be used for this.
                cursor.execute(
                    "SELECT value, path FROM fragment_mark"
                    " WHERE book_id = %s AND type = 'note'", (book_id,))
                fragments_by_note: dict[str, set[str]] = {}
                for value, path in cursor.fetchall():
                    fragments_by_note.setdefault(value, set()).add(path)

                for note in notes:
                    note_id = note.id or note.anchor or ""
                    if not note_id:
                        continue
                    cursor.execute(
                        """
                        INSERT INTO note (book_id, note_id, label, text, anchor)
                        VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
                        """,
                        (book_id, note_id, note.label, note.text, note.anchor),
                    )
                    for path in fragments_by_note.get(note_id, ()):
                        cursor.execute(
                            """
                            INSERT INTO note_reference (book_id, note_id, fragment_path)
                            VALUES (%s,%s,%s) ON CONFLICT DO NOTHING
                            """,
                            (book_id, note_id, path),
                        )

    def delete_for_book(self, book_id: int) -> None:
        with connect() as connection:
            connection.execute("DELETE FROM note WHERE book_id = %s", (book_id,))

    def get_many(self, book_id: int) -> list[Note]:
        with connect() as connection:
            rows = connection.execute(
                """
                SELECT n.note_id, n.label, n.text, n.anchor,
                       coalesce(array_agg(r.fragment_path ORDER BY r.fragment_path)
                                FILTER (WHERE r.fragment_path IS NOT NULL), '{}')
                  FROM note n
                  LEFT JOIN note_reference r
                         ON r.book_id = n.book_id AND r.note_id = n.note_id
                 WHERE n.book_id = %s
                 GROUP BY n.note_id, n.label, n.text, n.anchor
                """,
                (book_id,),
            ).fetchall()
        return [Note(id=row[0], label=row[1], text=row[2], anchor=row[3],
                     references=list(row[4] or [])) for row in rows]
