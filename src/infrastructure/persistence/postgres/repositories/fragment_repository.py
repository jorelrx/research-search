"""Fragment persistence."""
from __future__ import annotations

import json

from infrastructure.persistence.legacy_names import column as c, table as t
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
                    f"DELETE FROM {t('fragment')} WHERE {c('book_id')} = %s",
                    (fragments[0].book_id,)
                )
                
                # Insert new fragments
                for fragment in fragments:
                    cursor.execute(
                        f"""
                        INSERT INTO {t('fragment')} (
                            {c('book_id')}, {c('path')}, {c('division_path')}, {c('work_key')},
                            {c('global_order')}, {c('breadcrumb')}, {c('division_title')},
                            {c('text')}, {c('indexed_text')}, {c('type')}, {c('role')},
                            {c('voice')}, {c('language')}, {c('fts_config')}, {c('authors')},
                            {c('year')}, {c('word_count')}, {c('page')}, {c('anchor')},
                            {c('confidence')}, {c('synthetic_division')}, {c('indexable')},
                            {c('structure')}, {c('marks')}, tsv
                        )
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, to_tsvector(%s::regconfig, unaccent(%s)))
                        """,
                        (
                            fragment.book_id, fragment.path, fragment.division_path, fragment.work_key,
                            fragment.global_order, fragment.breadcrumb, fragment.division_title,
                            fragment.text, fragment.indexed_text, fragment.type, fragment.role,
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
                    f"DELETE FROM {t('fragment')} WHERE {c('book_id')} = %s",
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
                        SELECT {c('book_id')}, {c('path')}, {c('division_path')}, {c('work_key')},
                               {c('global_order')}, {c('breadcrumb')}, {c('division_title')},
                               {c('text')}, {c('indexed_text')}, {c('type')}, {c('role')},
                               {c('voice')}, {c('language')}, {c('fts_config')}, {c('authors')},
                               {c('year')}, {c('word_count')}, {c('page')}, {c('anchor')},
                               {c('confidence')}, {c('synthetic_division')}, {c('indexable')},
                               {c('structure')}, {c('marks')}
                        FROM {t('fragment')}
                        WHERE {c('book_id')} = %s AND {c('path')} = %s
                        """,
                        (book_id, path)
                    )
                    
                    row = cursor.fetchone()
                    if row:
                        fragments.append(Fragment(
                            book_id=row[0], path=row[1], division_path=row[2], work_key=row[3],
                            global_order=row[4], breadcrumb=row[5], division_title=row[6],
                            text=row[7], indexed_text=row[8], type=row[9], role=row[10],
                            voice=row[11], language=row[12], fts_config=row[13], authors=row[14],
                            year=row[15], word_count=row[16], page=row[17], anchor=row[18],
                            confidence=row[19], synthetic_division=row[20], indexable=row[21],
                            structure=row[22] if row[22] else {}, marks=row[23] if row[23] else [],
                        ))
        
        return fragments

    def neighbours(self, book_id: int, global_order: int, radius: int) -> list[Fragment]:
        """Get neighbouring fragments around a given global order."""
        fragments = []
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT {c('book_id')}, {c('path')}, {c('division_path')}, {c('work_key')},
                           {c('global_order')}, {c('breadcrumb')}, {c('division_title')},
                           {c('text')}, {c('indexed_text')}, {c('type')}, {c('role')},
                           {c('voice')}, {c('language')}, {c('fts_config')}, {c('authors')},
                           {c('year')}, {c('word_count')}, {c('page')}, {c('anchor')},
                           {c('confidence')}, {c('synthetic_division')}, {c('indexable')},
                           {c('structure')}, {c('marks')}
                    FROM {t('fragment')}
                    WHERE {c('book_id')} = %s
                      AND {c('global_order')} BETWEEN %s AND %s
                    ORDER BY {c('global_order')}
                    """,
                    (book_id, global_order - radius, global_order + radius)
                )
                
                for row in cursor.fetchall():
                    fragments.append(Fragment(
                        book_id=row[0], path=row[1], division_path=row[2], work_key=row[3],
                        global_order=row[4], breadcrumb=row[5], division_title=row[6],
                        text=row[7], indexed_text=row[8], type=row[9], role=row[10],
                        voice=row[11], language=row[12], fts_config=row[13], authors=row[14],
                        year=row[15], word_count=row[16], page=row[17], anchor=row[18],
                        confidence=row[19], synthetic_division=row[20], indexable=row[21],
                        structure=row[22] if row[22] else {}, marks=row[23] if row[23] else [],
                    ))
        
        return fragments
