"""Book, author, and division persistence."""
from __future__ import annotations

import json

from infrastructure.persistence.legacy_names import column as c, table as t
from infrastructure.persistence.postgres.connection import connect

from domain.documents.book import Book
from domain.chunking.fragment import Fragment
from domain.parsing.book_structure import BookStructure, Division
from shared.utils.text import slug


class BookRepository:
    """Book, author, and division CRUD."""

    def save(self, book: Book) -> None:
        """Save the book row. Call `save_structure` separately for authors/divisions —
        those need the full BookStructure (authors' birth/death years, the
        division tree), which the bibliographic `Book` entity does not carry."""
        with connect() as connection:
            with connection.cursor() as cursor:
                self._save_book(cursor, book)

    def save_structure(self, structure: BookStructure, fragments: list[Fragment]) -> None:
        """Save authors/translators and the division tree for a parsed book.

        Divisions are aggregated from `fragments` (word/fragment counts per
        division path) because that is where those totals are computed —
        mirrors `ChunkBook`'s reading-order traversal.
        """
        with connect() as connection:
            with connection.cursor() as cursor:
                self._save_authors(cursor, structure)
                self._save_divisions(cursor, structure, fragments)

    def _save_authors(self, cursor, structure: BookStructure) -> None:
        """Save authors and translators."""
        cursor.execute(
            f"DELETE FROM {t('book_author')} WHERE {c('book_id')} = %s",
            (structure.id,)
        )
        for contribution, people in (("autor", structure.authors),
                                      ("tradutor", structure.translators)):
            for person in people:
                key = slug(person.name)
                if not key:
                    continue
                cursor.execute(
                    f"""INSERT INTO {t('author')} (
                            {c('slug')}, {c('name')}, {c('birth_year')}, {c('death_year')})
                        VALUES (%s,%s,%s,%s) ON CONFLICT ({c('slug')}) DO NOTHING""",
                    (key, person.name, person.birth_year, person.death_year),
                )
                cursor.execute(
                    f"""INSERT INTO {t('book_author')} (
                            {c('book_id')}, {c('slug')}, {c('contribution')})
                        VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""",
                    (structure.id, key, contribution),
                )

    def _save_divisions(self, cursor, structure: BookStructure,
                         fragments: list[Fragment]) -> None:
        cursor.execute(f"DELETE FROM {t('division')} WHERE {c('book_id')} = %s", (structure.id,))
        has_translator = bool(structure.translators)
        ranges: dict[str, list[int]] = {}
        counts: dict[str, list[int]] = {}
        for fragment in fragments:
            span = ranges.setdefault(fragment.division_path, [fragment.global_order] * 2)
            span[0] = min(span[0], fragment.global_order)
            span[1] = max(span[1], fragment.global_order)
            count = counts.setdefault(fragment.division_path, [0, 0])
            count[0] += 1
            count[1] += fragment.word_count

        def descend(division: Division, parent: str | None, order: int) -> None:
            title = division.title or division.label or ""
            start, end = ranges.get(division.path, (None, None))
            n_fragments, n_words = counts.get(division.path, (0, 0))
            cursor.execute(
                f"""
                INSERT INTO {t('division')} (
                    {c('book_id')}, {c('path')}, {c('parent_path')}, {c('order')},
                    {c('depth')}, {c('type')}, {c('role')}, {c('voice')}, {c('title')},
                    {c('label')}, {c('detected_number')}, {c('anchor')}, {c('origin')},
                    {c('synthetic')}, {c('confidence')}, {c('global_order_start')},
                    {c('global_order_end')}, {c('fragment_count')}, {c('word_count')},
                    {c('title_tsv')})
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                        to_tsvector(%s::regconfig, unaccent(%s)))
                """,
                (structure.id, division.path, parent, order, division.depth,
                 division.type, division.role, self._voice_of(division.role, has_translator),
                 title, division.label, division.detected_number, division.anchor,
                 division.origin, division.synthetic, division.confidence,
                 start, end, n_fragments, n_words,
                 self._fts_config_of((structure.languages or ["en"])[0]), title),
            )
            for index, child in enumerate(division.divisions, start=1):
                descend(child, division.path, index)

        for index, root in enumerate(structure.divisions, start=1):
            descend(root, None, index)

    def _voice_of(self, role: str, has_translator: bool) -> str:
        if role == "content":
            return "author"
        if role == "title_page":
            return "editor"
        editorial_roles = {
            "preface", "introduction", "notes", "appendix", "glossary", "index",
            "bibliography", "dedication", "epigraph", "acknowledgements",
            "prologue", "epilogue",
        }
        if role in editorial_roles:
            return "translator" if has_translator else "editor"
        return "unknown"

    def _fts_config_of(self, language: str) -> str:
        dictionaries = {
            "pt": "portuguese", "en": "english", "es": "spanish",
            "fr": "french", "de": "german", "it": "italian",
        }
        return dictionaries.get((language or "").lower()[:2], "simple")

    def _save_book(self, cursor, book: Book) -> None:
        cursor.execute(
            f"""
            INSERT INTO {t('book')} (
                {c('book_id')}, {c('work_key')}, {c('title')}, {c('subtitle')},
                {c('languages')}, {c('publication_year')}, {c('publisher')},
                {c('subjects')}, {c('gutenberg_url')}, {c('html_url')},
                {c('strategy')}, {c('confidence')}, {c('coverage')}, {c('warnings')}
            )
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT ({c('book_id')}) DO UPDATE SET
                {c('work_key')}=EXCLUDED.{c('work_key')},
                {c('title')}=EXCLUDED.{c('title')},
                {c('subtitle')}=EXCLUDED.{c('subtitle')},
                {c('languages')}=EXCLUDED.{c('languages')},
                {c('publication_year')}=EXCLUDED.{c('publication_year')},
                {c('publisher')}=EXCLUDED.{c('publisher')},
                {c('subjects')}=EXCLUDED.{c('subjects')},
                {c('gutenberg_url')}=EXCLUDED.{c('gutenberg_url')},
                {c('html_url')}=EXCLUDED.{c('html_url')},
                {c('strategy')}=EXCLUDED.{c('strategy')},
                {c('confidence')}=EXCLUDED.{c('confidence')},
                {c('coverage')}=EXCLUDED.{c('coverage')},
                {c('warnings')}=EXCLUDED.{c('warnings')}
            """,
            (
                book.id, book.work_key, book.title, book.subtitle,
                book.languages, book.publication_year, book.publisher,
                book.subjects, book.gutenberg_url, book.html_url,
                book.strategy, book.confidence, book.coverage,
                json.dumps(book.warnings, ensure_ascii=False),
            ),
        )

    def delete(self, book_id: int) -> None:
        """Delete book by ID."""
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"DELETE FROM {t('book')} WHERE {c('book_id')} = %s",
                    (book_id,)
                )

    def get(self, book_id: int) -> Book | None:
        """Get book by ID."""
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT {c('book_id')}, {c('work_key')}, {c('title')}, {c('subtitle')},
                           {c('languages')}, {c('publication_year')}, {c('publisher')},
                           {c('subjects')}, {c('gutenberg_url')}, {c('html_url')},
                           {c('strategy')}, {c('confidence')}, {c('coverage')}, {c('warnings')}
                    FROM {t('book')}
                    WHERE {c('book_id')} = %s
                    """,
                    (book_id,)
                )
                row = cursor.fetchone()
                if not row:
                    return None
                
                return Book(
                    id=row[0], work_key=row[1], title=row[2], subtitle=row[3],
                    languages=row[4], publication_year=row[5], publisher=row[6],
                    subjects=row[7], gutenberg_url=row[8], html_url=row[9],
                    strategy=row[10], confidence=row[11], coverage=row[12],
                    warnings=row[13] if row[13] else [],
                )

    def list_all(self) -> list[Book]:
        """List all books."""
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT {c('book_id')}, {c('work_key')}, {c('title')}, {c('subtitle')},
                           {c('languages')}, {c('publication_year')}, {c('publisher')},
                           {c('subjects')}, {c('gutenberg_url')}, {c('html_url')},
                           {c('strategy')}, {c('confidence')}, {c('coverage')}, {c('warnings')}
                    FROM {t('book')}
                    ORDER BY {c('title')}
                    """
                )
                
                books = []
                for row in cursor.fetchall():
                    books.append(Book(
                        id=row[0], work_key=row[1], title=row[2], subtitle=row[3],
                        languages=row[4], publication_year=row[5], publisher=row[6],
                        subjects=row[7], gutenberg_url=row[8], html_url=row[9],
                        strategy=row[10], confidence=row[11], coverage=row[12],
                        warnings=row[13] if row[13] else [],
                    ))
                return books
