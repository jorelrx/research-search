"""Book, author, and division persistence."""
from __future__ import annotations

import json

from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.vocabulary_repository import (
    VocabularyRepository,
)

from domain.documents.book import Book, BookMetadata
from domain.chunking.fragment import Fragment
from domain.parsing.book_structure import BookStructure, Division
from shared.utils.text import slug


_BOOK_COLUMNS = """id, work_key, title, subtitle, raw_title,
                   publication_year, publisher, publication_place,
                   original_publication, release_date, credits, rights,
                   copyright, media_type, download_count,
                   gutenberg_url, html_url"""


def _row_to_book(row) -> Book:
    return Book(
        id=row[0], work_key=row[1], title=row[2], subtitle=row[3], raw_title=row[4],
        publication_year=row[5], publisher=row[6] or "", publication_place=row[7] or "",
        original_publication=row[8] or "", release_date=row[9] or "",
        credits=row[10] or "", rights=row[11] or "", copyright=row[12],
        media_type=row[13] or "", download_count=row[14],
        gutenberg_url=row[15] or "", html_url=row[16] or "",
    )


class BookRepository:
    """Book, author, and division CRUD."""

    def __init__(self) -> None:
        self._vocabulary = VocabularyRepository()

    def save(self, book: Book) -> None:
        """Save the book row. Call `save_structure` separately for authors/divisions —
        those need the full BookStructure (authors' birth/death years, the
        division tree), which the bibliographic `Book` entity does not carry."""
        with connect() as connection:
            with connection.cursor() as cursor:
                self._save_book(cursor, book)

    def save_structure(self, structure: BookStructure, fragments: list[Fragment]) -> None:
        """Save the catalogue, authors/translators/editors and the division tree.

        Divisions are aggregated from `fragments` (word/fragment counts per
        division path) because that is where those totals are computed —
        mirrors `ChunkBook`'s reading-order traversal.
        """
        with connect() as connection:
            with connection.cursor() as cursor:
                self._save_catalogue(cursor, structure)
                self._save_authors(cursor, structure)
                self._save_divisions(cursor, structure, fragments)

    _CATEGORY_PREFIX = "Category: "

    @staticmethod
    def _shelf_kind(label: str) -> tuple[str, str]:
        """(label without the prefix, kind).

        Gutendex ships two shelf taxonomies in one list: `Category: X` is
        Project Gutenberg's browse tree, a bare label is a curated bookshelf
        (`Harvard Classics`, `PT Contos`). Reading the literal prefix, not
        guessing.
        """
        if label.startswith(BookRepository._CATEGORY_PREFIX):
            return label[len(BookRepository._CATEGORY_PREFIX):].strip(), "category"
        return label.strip(), "named"

    def _save_catalogue(self, cursor, structure: BookStructure) -> None:
        """Shelves, subjects, languages, formats and summaries — all as relations."""
        book_id = structure.id
        for table in ("book_shelf", "book_subject", "book_language",
                      "book_format", "book_summary"):
            cursor.execute(f"DELETE FROM {table} WHERE book_id = %s", (book_id,))

        for raw in structure.shelves:
            label, kind = self._shelf_kind(raw)
            if not label:
                continue
            cursor.execute(
                "INSERT INTO shelf (label, kind) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                (label, kind))
            cursor.execute(
                "INSERT INTO book_shelf (book_id, shelf) VALUES (%s,%s)"
                " ON CONFLICT DO NOTHING", (book_id, label))

        for label in structure.subjects:
            label = label.strip()
            if not label:
                continue
            cursor.execute(
                "INSERT INTO subject (label) VALUES (%s) ON CONFLICT DO NOTHING",
                (label,))
            cursor.execute(
                "INSERT INTO book_subject (book_id, subject) VALUES (%s,%s)"
                " ON CONFLICT DO NOTHING", (book_id, label))

        for position, code in enumerate(structure.languages):
            code = (code or "").strip().lower()
            if not code:
                continue
            # Gutendex returns any ISO code; a language with no FTS dictionary
            # falls back to 'simple', which is what the old code did anyway.
            cursor.execute(
                "INSERT INTO language (code, fts_config) VALUES (%s,'simple')"
                " ON CONFLICT (code) DO NOTHING", (code,))
            cursor.execute(
                "INSERT INTO book_language (book_id, code, position) VALUES (%s,%s,%s)"
                " ON CONFLICT DO NOTHING", (book_id, code, position))

        for mime, url in (structure.formats or {}).items():
            cursor.execute(
                "INSERT INTO book_format (book_id, mime, url) VALUES (%s,%s,%s)"
                " ON CONFLICT (book_id, mime) DO UPDATE SET url = EXCLUDED.url",
                (book_id, mime, url))

        for position, text in enumerate(structure.summaries):
            cursor.execute(
                "INSERT INTO book_summary (book_id, position, text) VALUES (%s,%s,%s)"
                " ON CONFLICT DO NOTHING", (book_id, position, text))

        cursor.execute(
            "UPDATE book SET source_metadata = %s, source_fetched_at = now()"
            " WHERE id = %s",
            (json.dumps(structure.source_metadata, ensure_ascii=False), book_id))

    def _save_authors(self, cursor, structure: BookStructure) -> None:
        """Save authors and translators."""
        cursor.execute(
            f"DELETE FROM book_author WHERE book_id = %s",
            (structure.id,)
        )
        for contribution, people in (("author", structure.authors),
                                      ("translator", structure.translators),
                                      ("editor", structure.editors)):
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
        cursor.execute("DELETE FROM division WHERE book_id = %s", (structure.id,))
        cursor.execute("DELETE FROM book_toc_entry WHERE book_id = %s", (structure.id,))

        for position, entry in enumerate(structure.original_toc):
            cursor.execute(
                "INSERT INTO book_toc_entry (book_id, position, title, anchor, level)"
                " VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (structure.id, position, entry.title, entry.anchor, entry.level))

        has_translator = bool(structure.translators)
        fts_config = self._fts_config_of((structure.languages or ["en"])[0])
        ranges: dict[str, list[int]] = {}
        counts: dict[str, list[int]] = {}
        for fragment in fragments:
            span = ranges.setdefault(fragment.division_path, [fragment.global_order] * 2)
            span[0] = min(span[0], fragment.global_order)
            span[1] = max(span[1], fragment.global_order)
            count = counts.setdefault(fragment.division_path, [0, 0])
            count[0] += 1
            count[1] += fragment.word_count

        illustrations: list[tuple] = []

        def descend(division: Division, parent: str | None, order: int) -> None:
            title = division.title or division.label or ""
            start, end = ranges.get(division.path, (None, None))
            n_fragments, n_words = counts.get(division.path, (0, 0))
            cursor.execute(
                """
                INSERT INTO division (
                    book_id, path, parent_path, "order",
                    depth, type, role, voice, title,
                    label, detected_number, anchor,
                    global_order_start, global_order_end,
                    fragment_count, paragraph_count, word_count,
                    title_tsv)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                        to_tsvector(%s::regconfig, unaccent(%s)))
                """,
                (structure.id, division.path, parent, order, division.depth,
                 division.type or None,                 # '' is not a type
                 division.role, self._voice_of(division.role, has_translator),
                 title, division.label, division.detected_number, division.anchor,
                 start, end, n_fragments, len(division.paragraphs), n_words,
                 fts_config, title),
            )
            for position, illustration in enumerate(division.illustrations):
                illustrations.append((structure.id, division.path, position,
                                      illustration.src, illustration.alt))
            for index, child in enumerate(division.divisions, start=1):
                descend(child, division.path, index)

        for index, root in enumerate(structure.divisions, start=1):
            descend(root, None, index)

        # After every division exists: the foreign key is composite.
        for row in illustrations:
            cursor.execute(
                "INSERT INTO illustration (book_id, division_path, position, src, alt)"
                " VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", row)

    def _voice_of(self, role: str, has_translator: bool) -> str:
        if role == "content":
            return "author"
        if role == "title_page":
            return "editor"
        if role in self._vocabulary.editorial_roles():
            return "translator" if has_translator else "editor"
        return "unknown"

    def _fts_config_of(self, language: str) -> str:
        code = (language or "").lower()[:2]
        return self._vocabulary.fts_configs().get(code, "simple")

    def _save_book(self, cursor, book: Book) -> None:
        cursor.execute(
            """
            INSERT INTO book (
                id, work_key, title, subtitle, raw_title,
                publication_year, publisher, publication_place,
                original_publication, release_date, credits, rights,
                copyright, media_type, download_count,
                gutenberg_url, html_url
            )
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (id) DO UPDATE SET
                work_key=EXCLUDED.work_key,
                title=EXCLUDED.title,
                subtitle=EXCLUDED.subtitle,
                raw_title=EXCLUDED.raw_title,
                publication_year=EXCLUDED.publication_year,
                publisher=EXCLUDED.publisher,
                publication_place=EXCLUDED.publication_place,
                original_publication=EXCLUDED.original_publication,
                release_date=EXCLUDED.release_date,
                credits=EXCLUDED.credits,
                rights=EXCLUDED.rights,
                copyright=EXCLUDED.copyright,
                media_type=EXCLUDED.media_type,
                download_count=EXCLUDED.download_count,
                gutenberg_url=EXCLUDED.gutenberg_url,
                html_url=EXCLUDED.html_url
            """,
            (
                book.id, book.work_key, book.title, book.subtitle, book.raw_title,
                book.publication_year, book.publisher, book.publication_place,
                book.original_publication, book.release_date, book.credits, book.rights,
                book.copyright, book.media_type, book.download_count,
                book.gutenberg_url, book.html_url,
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
            row = connection.execute(
                f"SELECT {_BOOK_COLUMNS} FROM book WHERE id = %s", (book_id,)).fetchone()
        return _row_to_book(row) if row else None

    def list_all(self) -> list[Book]:
        """List all books."""
        with connect() as connection:
            rows = connection.execute(
                f"SELECT {_BOOK_COLUMNS} FROM book ORDER BY title").fetchall()
        return [_row_to_book(row) for row in rows]

    def metadata_for(self, book_id: int) -> BookMetadata | None:
        """Implements domain.documents.ports.BookMetadataReader.

        Authors, subjects and languages all come from their own tables, each
        ordered so the embedded text is stable across rebuilds — an unordered
        aggregate would change the vector without the book changing.
        """
        with connect() as connection:
            row = connection.execute(
                """
                SELECT b.id, b.title, b.subtitle,
                       (SELECT coalesce(array_agg(bs.subject ORDER BY bs.subject), '{}')
                          FROM book_subject bs WHERE bs.book_id = b.id),
                       (SELECT coalesce(array_agg(bl.code ORDER BY bl.position), '{}')
                          FROM book_language bl WHERE bl.book_id = b.id),
                       (SELECT coalesce(array_agg(a.name ORDER BY a.name), '{}')
                          FROM book_author ba JOIN author a ON a.slug = ba.slug
                         WHERE ba.book_id = b.id AND ba.contribution = 'author')
                  FROM book b
                 WHERE b.id = %(book_id)s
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

    def completed_ids(self) -> list[int]:
        """The books whose ingestion completed: a `book` row is written in
        stage 3, before the vectors, so `all_ids` also holds books a search
        cannot reach yet."""
        with connect() as connection:
            rows = connection.execute(
                "SELECT b.id FROM book b JOIN ingestion i ON i.book_id = b.id "
                "WHERE i.stage = 'completed' AND i.status = 'ok' ORDER BY b.id").fetchall()
        return [row[0] for row in rows]

    def catalogue_for(self, book_id: int) -> dict:
        """Shelves, subjects, languages, summaries, formats, editors, the
        fragment count and the mind phase (None: no row) of one book."""
        with connect() as connection:
            row = connection.execute(
                """
                SELECT (SELECT coalesce(array_agg(shelf ORDER BY shelf), '{}')
                          FROM book_shelf WHERE book_id = %(id)s),
                       (SELECT coalesce(array_agg(subject ORDER BY subject), '{}')
                          FROM book_subject WHERE book_id = %(id)s),
                       (SELECT coalesce(array_agg(code ORDER BY position), '{}')
                          FROM book_language WHERE book_id = %(id)s),
                       (SELECT coalesce(array_agg(text ORDER BY position), '{}')
                          FROM book_summary WHERE book_id = %(id)s),
                       (SELECT coalesce(jsonb_object_agg(mime, url), '{}'::jsonb)
                          FROM book_format WHERE book_id = %(id)s),
                       (SELECT coalesce(array_agg(a.name ORDER BY a.name), '{}')
                          FROM book_author ba JOIN author a ON a.slug = ba.slug
                         WHERE ba.book_id = %(id)s AND ba.contribution = 'editor'),
                       (SELECT count(*) FROM fragment WHERE book_id = %(id)s),
                       (SELECT phase FROM book_mind WHERE book_id = %(id)s)
                """,
                {"id": book_id},
            ).fetchone()
        return {"shelves": list(row[0] or []), "subjects": list(row[1] or []),
                "languages": list(row[2] or []), "summaries": list(row[3] or []),
                "formats": dict(row[4] or {}), "editors": list(row[5] or []),
                "fragments": int(row[6]), "mind_phase": row[7]}

    def catalogue_for_all(self) -> dict[int, dict]:
        """Same shape as `catalogue_for`, for every book in the acervo, in one
        query — the list endpoint reads this once instead of paying one
        `catalogue_for` per book (an N+1 that would only get worse as the
        acervo grows)."""
        with connect() as connection:
            rows = connection.execute(
                """
                SELECT b.id,
                       coalesce(sh.shelves, '{}'),
                       coalesce(su.subjects, '{}'),
                       coalesce(la.languages, '{}'),
                       coalesce(sm.summaries, '{}'),
                       coalesce(fo.formats, '{}'::jsonb),
                       coalesce(ed.editors, '{}'),
                       coalesce(fr.fragments, 0),
                       mi.phase
                  FROM book b
                  LEFT JOIN book_mind mi ON mi.book_id = b.id
                  LEFT JOIN (SELECT book_id, array_agg(shelf ORDER BY shelf) AS shelves
                               FROM book_shelf GROUP BY book_id) sh ON sh.book_id = b.id
                  LEFT JOIN (SELECT book_id, array_agg(subject ORDER BY subject) AS subjects
                               FROM book_subject GROUP BY book_id) su ON su.book_id = b.id
                  LEFT JOIN (SELECT book_id, array_agg(code ORDER BY position) AS languages
                               FROM book_language GROUP BY book_id) la ON la.book_id = b.id
                  LEFT JOIN (SELECT book_id, array_agg(text ORDER BY position) AS summaries
                               FROM book_summary GROUP BY book_id) sm ON sm.book_id = b.id
                  LEFT JOIN (SELECT book_id, jsonb_object_agg(mime, url) AS formats
                               FROM book_format GROUP BY book_id) fo ON fo.book_id = b.id
                  LEFT JOIN (SELECT ba.book_id, array_agg(a.name ORDER BY a.name) AS editors
                               FROM book_author ba JOIN author a ON a.slug = ba.slug
                              WHERE ba.contribution = 'editor'
                              GROUP BY ba.book_id) ed ON ed.book_id = b.id
                  LEFT JOIN (SELECT book_id, count(*) AS fragments
                               FROM fragment GROUP BY book_id) fr ON fr.book_id = b.id
                """
            ).fetchall()
        return {row[0]: {"shelves": list(row[1] or []), "subjects": list(row[2] or []),
                        "languages": list(row[3] or []), "summaries": list(row[4] or []),
                        "formats": dict(row[5] or {}), "editors": list(row[6] or []),
                        "fragments": int(row[7]), "mind_phase": row[8]}
                for row in rows}
