"""Assertion ledger persistence: `assercao` + `enriquecimento` + `enriquecimento_janela`."""
from __future__ import annotations

import json

from domain.knowledge.assertion import Assertion
from infrastructure.persistence.postgres.connection import connect


class AssertionRepository:
    """Implements domain.knowledge.ports.AssertionRepository."""

    def start_pass(self, book_id: int, provider: str, model: str,
                    tier: float, tier_label: str) -> int:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO enrichment (
                        book_id, provider, model, tier,
                        tier_label)
                    VALUES (%s,%s,%s,%s,%s) RETURNING id
                    """,
                    (book_id, provider, model, tier, tier_label),
                )
                return cursor.fetchone()[0]

    def register_batch(self, enrichment_id: int, batch: int,
                        start_path: str, end_path: str) -> None:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO enrichment_batch (
                        enrichment_id, batch, start_path,
                        end_path, status)
                    VALUES (%s,%s,%s,%s,'pending')
                    """,
                    (enrichment_id, batch, start_path, end_path),
                )

    def mark_batch(self, enrichment_id: int, batch: int, status: str,
                    error: str | None = None) -> None:
        with connect() as connection:
            with connection.cursor() as cursor:
                if error is None:
                    cursor.execute(
                        f"""
                        UPDATE enrichment_batch SET status='ok',
                            updated_at=now()
                         WHERE enrichment_id=%s AND batch=%s
                        """,
                        (enrichment_id, batch),
                    )
                else:
                    cursor.execute(
                        f"""
                        UPDATE enrichment_batch SET status='error',
                            error=%s, updated_at=now()
                         WHERE enrichment_id=%s AND batch=%s
                        """,
                        (error[:500], enrichment_id, batch),
                    )

    def finish_pass(self, enrichment_id: int, batches_ok: int, batches_failed: int) -> None:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE enrichment SET finished_at=now(),
                        batches_ok=%s, batches_failed=%s
                     WHERE id=%s
                    """,
                    (batches_ok, batches_failed, enrichment_id),
                )

    def save(self, enrichment_id: int, book_id: int, batch: int, assertion: Assertion) -> None:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO assertion (
                        enrichment_id, book_id, batch, type,
                        subject, predicate, object, source_path,
                        content, confidence, weight)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (enrichment_id, book_id, batch, assertion.type, assertion.subject,
                     assertion.predicate, assertion.object, assertion.source_path,
                     json.dumps(assertion.content, ensure_ascii=False),
                     assertion.confidence, assertion.weight),
                )

    def fragments_for_book(self, book_id: int) -> list[tuple[str, str, str]]:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT path, text, language
                      FROM fragment
                     WHERE book_id = %s AND indexable
                     ORDER BY global_order
                    """,
                    (book_id,),
                )
                return cursor.fetchall()

    def fragments_with_order(self, book_id: int) -> list[tuple[str, int, int, str]]:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT path, global_order, word_count, text
                      FROM fragment
                     WHERE book_id = %s AND indexable
                     ORDER BY global_order
                    """,
                    (book_id,),
                )
                return cursor.fetchall()

    def affected_entities(self, book_ids: list[int]) -> set[str]:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT subject FROM assertion
                     WHERE book_id = ANY(%s) AND type='mention'
                    UNION
                    SELECT subject FROM assertion
                     WHERE book_id = ANY(%s) AND type='relation'
                    UNION
                    SELECT object FROM assertion
                     WHERE book_id = ANY(%s) AND type='relation'
                       AND object IS NOT NULL
                    """,
                    (book_ids, book_ids, book_ids),
                )
                return {row[0] for row in cursor.fetchall()}

    def mention_rows(self, entity_key: str) -> list[dict]:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT a.confidence, e.tier, e.model,
                           a.content, e.provider, a.source_path,
                           a.book_id
                      FROM assertion a
                      JOIN enrichment e ON e.id = a.enrichment_id
                     WHERE a.subject = %s AND a.type = 'mention'
                    """,
                    (entity_key,),
                )
                return [
                    {"confidence": row[0], "tier": row[1], "model": row[2],
                     "content": row[3], "provider": row[4], "source_path": row[5],
                     "book_id": row[6]}
                    for row in cursor.fetchall()
                ]

    def relation_groups(self, book_ids: list[int]) -> dict[tuple[str, str, str], list[dict]]:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT a.subject, a.predicate, a.object,
                           a.confidence, e.tier, e.model,
                           a.source_path, e.provider
                      FROM assertion a
                      JOIN enrichment e ON e.id = a.enrichment_id
                     WHERE a.type = 'relation'
                       AND (a.subject, a.predicate, a.object) IN (
                           SELECT DISTINCT subject, predicate, object
                             FROM assertion
                            WHERE book_id = ANY(%s) AND type = 'relation'
                       )
                    """,
                    (book_ids,),
                )
                groups: dict[tuple[str, str, str], list[dict]] = {}
                for row in cursor.fetchall():
                    key = (row[0], row[1], row[2])
                    groups.setdefault(key, []).append({
                        "subject": row[0], "predicate": row[1], "object": row[2],
                        "confidence": row[3], "tier": row[4], "model": row[5],
                        "source_path": row[6], "provider": row[7],
                    })
                return groups
