"""Fragment persistence."""
from __future__ import annotations

import json

from infrastructure.persistence.postgres.connection import connect

from domain.chunking.fragment import Fragment


class FragmentRepository:
    """Fragment CRUD operations."""

    def save_many(self, fragments: list[Fragment]) -> int:
        """Save multiple fragments."""
        if not fragments:
            return 0
            
        with connect() as connection:
            with connection.cursor() as cursor:
                # Delete existing fragments for this book
                cursor.execute(
                    f"DELETE FROM fragment WHERE book_id = %s",
                    (fragments[0].book_id,)
                )
                
                # Insert new fragments
                for fragment in fragments:
                    cursor.execute(
                        f"""
                        INSERT INTO fragment (
                            book_id, path, division_path, work_key,
                            global_order, breadcrumb, division_title,
                            text, type, role,
                            voice, language, fts_config, authors,
                            year, word_count, page, anchor,
                            confidence, synthetic_division, indexable,
                            structure, marks, tsv
                        )
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, to_tsvector(%s::regconfig, unaccent(%s)))
                        """,
                        (
                            fragment.book_id, fragment.path, fragment.division_path, fragment.work_key,
                            fragment.global_order, fragment.breadcrumb, fragment.division_title,
                            fragment.text, fragment.type, fragment.role,
                            fragment.voice, fragment.language, fragment.fts_config, fragment.authors,
                            fragment.year, fragment.word_count, fragment.page, fragment.anchor,
                            fragment.confidence, fragment.synthetic_division, fragment.indexable,
                            json.dumps(fragment.structure, ensure_ascii=False),
                            json.dumps(fragment.marks, ensure_ascii=False),
                            fragment.fts_config, fragment.text,
                        ),
                    )
        
        return len(fragments)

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
                        SELECT book_id, path, division_path, work_key,
                               global_order, breadcrumb, division_title,
                               text, type, role,
                               voice, language, fts_config, authors,
                               year, word_count, page, anchor,
                               confidence, synthetic_division, indexable,
                               structure, marks
                        FROM fragment
                        WHERE book_id = %s AND path = %s
                        """,
                        (book_id, path)
                    )
                    
                    row = cursor.fetchone()
                    if row:
                        fragments.append(Fragment(
                            book_id=row[0], path=row[1], division_path=row[2], work_key=row[3],
                            global_order=row[4], breadcrumb=row[5], division_title=row[6],
                            text=row[7], type=row[8], role=row[9],
                            voice=row[10], language=row[11], fts_config=row[12], authors=row[13],
                            year=row[14], word_count=row[15], page=row[16], anchor=row[17],
                            confidence=row[18], synthetic_division=row[19], indexable=row[20],
                            structure=row[21] if row[21] else {}, marks=row[22] if row[22] else [],
                        ))
        
        return fragments

    def for_book(self, book_id: int) -> list[Fragment]:
        """Every fragment of a book, in reading order.

        The read path behind `acervo reindex`: Postgres holds the text, so
        rebuilding the vectors never has to touch the network or the parser.
        """
        fragments = []
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT book_id, path, division_path, work_key,
                           global_order, breadcrumb, division_title,
                           text, type, role,
                           voice, language, fts_config, authors,
                           year, word_count, page, anchor,
                           confidence, synthetic_division, indexable,
                           structure, marks
                    FROM fragment
                    WHERE book_id = %s
                    ORDER BY global_order
                    """,
                    (book_id,)
                )

                for row in cursor.fetchall():
                    fragments.append(Fragment(
                        book_id=row[0], path=row[1], division_path=row[2], work_key=row[3],
                        global_order=row[4], breadcrumb=row[5], division_title=row[6],
                        text=row[7], type=row[8], role=row[9],
                        voice=row[10], language=row[11], fts_config=row[12], authors=row[13],
                        year=row[14], word_count=row[15], page=row[16], anchor=row[17],
                        confidence=row[18], synthetic_division=row[19], indexable=row[20],
                        structure=row[21] if row[21] else {}, marks=row[22] if row[22] else [],
                    ))

        return fragments

    def neighbours(self, book_id: int, global_order: int, radius: int) -> list[Fragment]:
        """Get neighbouring fragments around a given global order."""
        fragments = []
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT book_id, path, division_path, work_key,
                           global_order, breadcrumb, division_title,
                           text, type, role,
                           voice, language, fts_config, authors,
                           year, word_count, page, anchor,
                           confidence, synthetic_division, indexable,
                           structure, marks
                    FROM fragment
                    WHERE book_id = %s
                      AND global_order BETWEEN %s AND %s
                    ORDER BY global_order
                    """,
                    (book_id, global_order - radius, global_order + radius)
                )
                
                for row in cursor.fetchall():
                    fragments.append(Fragment(
                        book_id=row[0], path=row[1], division_path=row[2], work_key=row[3],
                        global_order=row[4], breadcrumb=row[5], division_title=row[6],
                        text=row[7], type=row[8], role=row[9],
                        voice=row[10], language=row[11], fts_config=row[12], authors=row[13],
                        year=row[14], word_count=row[15], page=row[16], anchor=row[17],
                        confidence=row[18], synthetic_division=row[19], indexable=row[20],
                        structure=row[21] if row[21] else {}, marks=row[22] if row[22] else [],
                    ))
        
        return fragments
