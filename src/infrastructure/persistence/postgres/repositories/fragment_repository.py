"""Fragment persistence."""
from __future__ import annotations

import json

from infrastructure.persistence.postgres.connection import connect

from domain.chunking.fragment import Fragment

_FRAGMENT_COLUMNS = """book_id, path, division_path, work_key,
                       global_order, breadcrumb, division_title,
                       text, type, role,
                       voice, language, fts_config, authors,
                       year, word_count, page, anchor,
                       indexable, structure"""


def _row_to_fragment(row) -> Fragment:
    return Fragment(
        book_id=row[0], path=row[1], division_path=row[2], work_key=row[3],
        global_order=row[4], breadcrumb=row[5], division_title=row[6],
        text=row[7], type=row[8], role=row[9],
        voice=row[10], language=row[11], fts_config=row[12], authors=row[13],
        year=row[14], word_count=row[15], page=row[16], anchor=row[17],
        indexable=row[18], structure=row[19] if row[19] else {},
    )


_MARKS_FOR_BOOK = """
SELECT path, word_offset, type, value
  FROM fragment_mark
 WHERE book_id = %s
 ORDER BY path, word_offset
"""


class FragmentRepository:
    """Fragment CRUD operations."""

    def save_many(self, fragments: list[Fragment]) -> int:
        """Save multiple fragments and their marks."""
        if not fragments:
            return 0

        book_id = fragments[0].book_id
        with connect() as connection:
            with connection.cursor() as cursor:
                # fragment_mark cascades from fragment, so this clears both.
                cursor.execute("DELETE FROM fragment WHERE book_id = %s", (book_id,))

                for fragment in fragments:
                    cursor.execute(
                        f"""
                        INSERT INTO fragment ({_FRAGMENT_COLUMNS}, tsv)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                                to_tsvector(%s::regconfig, unaccent(%s)))
                        """,
                        (
                            fragment.book_id, fragment.path, fragment.division_path,
                            fragment.work_key, fragment.global_order, fragment.breadcrumb,
                            fragment.division_title, fragment.text, fragment.type,
                            fragment.role, fragment.voice, fragment.language,
                            fragment.fts_config, fragment.authors, fragment.year,
                            fragment.word_count, fragment.page, fragment.anchor,
                            fragment.indexable,
                            json.dumps(fragment.structure, ensure_ascii=False),
                            fragment.fts_config, fragment.text,
                        ),
                    )
                    for mark in fragment.marks:
                        cursor.execute(
                            """
                            INSERT INTO fragment_mark (
                                book_id, path, word_offset, type, value)
                            VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
                            """,
                            (fragment.book_id, fragment.path, mark["word_offset"],
                             mark["type"], mark["value"]),
                        )

        return len(fragments)

    def _marks_for_book(self, book_id: int) -> dict[str, list[dict]]:
        with connect() as connection:
            rows = connection.execute(_MARKS_FOR_BOOK, (book_id,)).fetchall()
        grouped: dict[str, list[dict]] = {}
        for path, word_offset, type_, value in rows:
            grouped.setdefault(path, []).append(
                {"word_offset": word_offset, "type": type_, "value": value})
        return grouped

    def _attach_marks(self, fragments: list[Fragment]) -> list[Fragment]:
        """Attach marks to fragments that may span more than one book.

        `_marks_for_book` is scoped to a single book, so a multi-book result
        (unlike `for_book`, which never mixes books) groups by `book_id`
        first — otherwise a path that happens to repeat across books could
        pick up another book's marks.
        """
        marks_by_book: dict[int, dict[str, list[dict]]] = {}
        for fragment in fragments:
            if fragment.book_id not in marks_by_book:
                marks_by_book[fragment.book_id] = self._marks_for_book(fragment.book_id)
            fragment.marks = marks_by_book[fragment.book_id].get(fragment.path, [])
        return fragments

    def delete_for_book(self, book_id: int) -> None:
        """Delete all fragments for a book."""
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"DELETE FROM fragment WHERE book_id = %s",
                    (book_id,)
                )

    def get_many(self, keys: list[str]) -> list[Fragment]:
        """Get fragments by their keys."""
        if not keys:
            return []

        fragments = []
        with connect() as connection:
            with connection.cursor() as cursor:
                # Parse keys to extract book_id and path
                parsed_keys = []
                for key in keys:
                    try:
                        book_id, path = key.split(":", 1)
                        parsed_keys.append((int(book_id), path))
                    except ValueError:
                        continue

                if not parsed_keys:
                    return []

                # Query fragments
                for book_id, path in parsed_keys:
                    cursor.execute(
                        f"""
                        SELECT {_FRAGMENT_COLUMNS}
                        FROM fragment
                        WHERE book_id = %s AND path = %s
                        """,
                        (book_id, path)
                    )

                    row = cursor.fetchone()
                    if row:
                        fragments.append(_row_to_fragment(row))

        return self._attach_marks(fragments)

    def for_book(self, book_id: int) -> list[Fragment]:
        """Every fragment of a book, in reading order.

        The read path behind `POST /books/{id}/reindex`: Postgres holds the text, so
        rebuilding the vectors never has to touch the network or the parser.
        """
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT {_FRAGMENT_COLUMNS}
                    FROM fragment
                    WHERE book_id = %s
                    ORDER BY global_order
                    """,
                    (book_id,)
                )
                fragments = [_row_to_fragment(row) for row in cursor.fetchall()]

        marks = self._marks_for_book(book_id)
        for fragment in fragments:
            fragment.marks = marks.get(fragment.path, [])
        return fragments

    def neighbours(self, book_id: int, global_order: int, radius: int) -> list[Fragment]:
        """Get neighbouring fragments around a given global order."""
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT {_FRAGMENT_COLUMNS}
                    FROM fragment
                    WHERE book_id = %s
                      AND global_order BETWEEN %s AND %s
                    ORDER BY global_order
                    """,
                    (book_id, global_order - radius, global_order + radius)
                )
                fragments = [_row_to_fragment(row) for row in cursor.fetchall()]
        return self._attach_marks(fragments)

    def one(self, book_id: int, path: str) -> Fragment | None:
        """A single passage by its canonical path — the citation lookup."""
        with connect() as connection:
            row = connection.execute(
                f"SELECT {_FRAGMENT_COLUMNS} FROM fragment "
                "WHERE book_id = %s AND path = %s", (book_id, path)).fetchone()
        return _row_to_fragment(row) if row else None

    def page(self, filters, limit: int, offset: int,
             division: str | None = None) -> tuple[int, list[Fragment]]:
        """Filter-only listing in reading order. No question, so no vector.

        `(book_id, global_order)` is what `fragment_order` indexes, which is
        why reading order is the free ordering and any other would not be.

        With `division`, every fragment of that division and its subdivisions,
        indexable or not: reading a chapter is reading all of it, a title or
        an epigraph kept out of the index included. Without it, only the
        indexable ones, as always.
        """
        clauses, params = [], {"limit": limit, "offset": offset}
        if division is not None:
            clauses.append("(division_path = %(d)s OR division_path LIKE %(d_prefix)s)")
            params["d"] = division
            params["d_prefix"] = (division.replace("\\", "\\\\").replace("%", "\\%")
                                  .replace("_", "\\_") + ".%")
        if filters.books:
            clauses.append("book_id = ANY(%(books)s)")
            params["books"] = filters.books
        if filters.authors:
            clauses.append("authors && %(authors)s")
            params["authors"] = filters.authors
        for name in ("language", "role", "voice"):
            value = getattr(filters, name, None)
            if value:
                clauses.append(f"{name} = %({name})s")
                params[name] = value
        where = " AND ".join(clauses if division is not None else ["indexable", *clauses])

        with connect() as connection:
            total = connection.execute(
                f"SELECT count(*) FROM fragment WHERE {where}", params).fetchone()[0]
            rows = connection.execute(
                f"SELECT {_FRAGMENT_COLUMNS} FROM fragment WHERE {where} "
                "ORDER BY book_id, global_order LIMIT %(limit)s OFFSET %(offset)s",
                params).fetchall()
        return total, [_row_to_fragment(row) for row in rows]

    def has_division(self, book_id: int, path: str) -> bool:
        with connect() as connection:
            return connection.execute(
                "SELECT 1 FROM division WHERE book_id = %s AND path = %s",
                (book_id, path)).fetchone() is not None
