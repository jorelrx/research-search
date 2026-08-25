"""Book, author, and division persistence."""
from __future__ import annotations

import json

from infrastructure.persistence.postgres.connection import connect

from domain.documents.book import Book, BookMetadata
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
            f"DELETE FROM book_author WHERE book_id = %s",
            (structure.id,)
        )
        for contribution, people in (("author", structure.authors),
                                      ("translator", structure.translators)):
            for person in people:
                key = slug(person.name)
                if not key:
                    continue
                cursor.execute(
                    f"""INSERT INTO author (
                            slug, name, birth_year, death_year)
                        VALUES (%s,%s,%s,%s) ON CONFLICT (slug) DO NOTHING""",
                    (key, person.name, person.birth_year, person.death_year),
                )
                cursor.execute(
                    f"""INSERT INTO book_author (
                            book_id, slug, contribution)
                        VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""",
                    (structure.id, key, contribution),
                )

    def _save_divisions(self, cursor, structure: BookStructure,
                         fragments: list[Fragment]) -> None:
        cursor.execute(f"DELETE FROM division WHERE book_id = %s", (structure.id,))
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
                INSERT INTO division (
                    book_id, path, parent_path, "order",
                    depth, type, role, voice, title,
                    label, detected_number, anchor, origin,
                    synthetic, confidence, global_order_start,
                    global_order_end, fragment_count, word_count,
                    title_tsv)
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
            INSERT INTO book (
                id, work_key, title, subtitle,
                languages, publication_year, publisher,
                subjects, gutenberg_url, html_url,
                strategy, confidence, coverage, warnings
            )
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (id) DO UPDATE SET
                work_key=EXCLUDED.work_key,
                title=EXCLUDED.title,
                subtitle=EXCLUDED.subtitle,
                languages=EXCLUDED.languages,
                publication_year=EXCLUDED.publication_year,
                publisher=EXCLUDED.publisher,
                subjects=EXCLUDED.subjects,
                gutenberg_url=EXCLUDED.gutenberg_url,
                html_url=EXCLUDED.html_url,
                strategy=EXCLUDED.strategy,
                confidence=EXCLUDED.confidence,
                coverage=EXCLUDED.coverage,
                warnings=EXCLUDED.warnings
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
                    f"DELETE FROM book WHERE id = %s",
                    (book_id,)
                )

    def get(self, book_id: int) -> Book | None:
        """Get book by ID."""
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT id, work_key, title, subtitle,
                           languages, publication_year, publisher,
                           subjects, gutenberg_url, html_url,
                           strategy, confidence, coverage, warnings
                    FROM book
                    WHERE id = %s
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
                    SELECT id, work_key, title, subtitle,
                           languages, publication_year, publisher,
                           subjects, gutenberg_url, html_url,
                           strategy, confidence, coverage, warnings
                    FROM book
                    ORDER BY title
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

    def metadata_for(self, book_id: int) -> BookMetadata | None:
        """Implements domain.documents.ports.BookMetadataReader.

        Authors come from `book_author` joined to `author`, ordered so the
        embedded text is stable across rebuilds — an unordered join would
        change the vector without the book changing.
        """
        with connect() as connection:
            row = connection.execute(
                """
                SELECT b.id, b.title, b.subtitle, b.subjects, b.languages,
                       coalesce(array_agg(a.name ORDER BY a.name)
                                FILTER (WHERE a.name IS NOT NULL), '{}') AS authors
                  FROM book b
                  LEFT JOIN book_author ba
                         ON ba.book_id = b.id AND ba.contribution = 'author'
                  LEFT JOIN author a ON a.slug = ba.slug
                 WHERE b.id = %(book_id)s
                 GROUP BY b.id, b.title, b.subtitle, b.subjects, b.languages
                """,
                {"book_id": book_id},
            ).fetchone()
        if row is None:
            return None
        return BookMetadata(
            id=row[0], title=row[1], subtitle=row[2] or "",
            subjects=list(row[3] or []), languages=list(row[4] or []),
            authors=list(row[5] or []),
        )

    def all_ids(self) -> list[int]:
        """Implements domain.documents.ports.BookMetadataReader."""
        with connect() as connection:
            rows = connection.execute("SELECT id FROM book ORDER BY id").fetchall()
        return [row[0] for row in rows]
