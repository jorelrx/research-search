"""Footnote persistence."""
from __future__ import annotations

from infrastructure.persistence.legacy_names import column as c, table as t
from infrastructure.persistence.postgres.connection import connect

from domain.documents.note import Note


class NoteRepository:
    """Footnote CRUD operations."""

    def save_many(self, book_id: int, notes: list[Note]) -> None:
        """Save multiple footnotes."""
        if not notes:
            return
            
        with connect() as connection:
            with connection.cursor() as cursor:
                # Delete existing notes for this book
                cursor.execute(
                    f"DELETE FROM {t('note')} WHERE {c('book_id')} = %s",
                    (book_id,)
                )
                
                # Insert new notes
                for note in notes:
                    cursor.execute(
                        f"""
                        INSERT INTO {t('note')} (
                            {c('book_id')}, {c('note_id')}, {c('label')}, {c('text')}, {c('references')}
                        )
                        VALUES (%s,%s,%s,%s,%s)
                        ON CONFLICT DO NOTHING
                        """,
                        (
                            book_id,
                            note.id or note.anchor or "",
                            note.label,
                            note.text,
                            ",".join(note.references) if note.references else "",
                        ),
                    )

    def delete_for_book(self, book_id: int) -> None:
        """Delete all notes for a book."""
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"DELETE FROM {t('note')} WHERE {c('book_id')} = %s",
                    (book_id,)
                )

    def get_many(self, book_id: int) -> list[Note]:
        """Get all notes for a book."""
        notes = []
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT {c('book_id')}, {c('note_id')}, {c('label')}, {c('text')}, {c('references')}
                    FROM {t('note')}
                    WHERE {c('book_id')} = %s
                    """,
                    (book_id,)
                )
                
                for row in cursor.fetchall():
                    notes.append(Note(
                        id=row[1],
                        label=row[2],
                        text=row[3],
                        references=row[4].split(",") if row[4] else [],
                    ))
        
        return notes
