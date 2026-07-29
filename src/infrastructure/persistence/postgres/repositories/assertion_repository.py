"""Assertion ledger persistence: `assercao` + `enriquecimento` + `enriquecimento_janela`."""
from __future__ import annotations

import json

from domain.knowledge.assertion import Assertion
from infrastructure.persistence.legacy_names import column as c
from infrastructure.persistence.legacy_names import table as t
from infrastructure.persistence.postgres.connection import connect


class AssertionRepository:
    """Implements domain.knowledge.ports.AssertionRepository."""

    def start_pass(self, book_id: int, provider: str, model: str,
                    tier: float, tier_label: str) -> int:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO {t('enrichment')} (
                        {c('book_id')}, {c('provider')}, {c('model')}, {c('tier')},
                        {c('tier_label')})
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
                    INSERT INTO {t('enrichment_batch')} (
                        {c('enrichment_id')}, {c('batch')}, {c('start_path')},
                        {c('end_path')}, {c('status')})
                    VALUES (%s,%s,%s,%s,'pendente')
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
                        UPDATE {t('enrichment_batch')} SET {c('status')}='ok',
                            {c('updated_at')}=now()
                         WHERE {c('enrichment_id')}=%s AND {c('batch')}=%s
                        """,
                        (enrichment_id, batch),
                    )
                else:
                    cursor.execute(
                        f"""
                        UPDATE {t('enrichment_batch')} SET {c('status')}='erro',
                            {c('error')}=%s, {c('updated_at')}=now()
                         WHERE {c('enrichment_id')}=%s AND {c('batch')}=%s
                        """,
                        (error[:500], enrichment_id, batch),
                    )

    def finish_pass(self, enrichment_id: int, batches_ok: int, batches_failed: int) -> None:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    UPDATE {t('enrichment')} SET {c('finished_at')}=now(),
                        {c('batches_ok')}=%s, {c('batches_failed')}=%s
                     WHERE id=%s
                    """,
                    (batches_ok, batches_failed, enrichment_id),
                )

    def save(self, enrichment_id: int, book_id: int, batch: int, assertion: Assertion) -> None:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    INSERT INTO {t('assertion')} (
                        {c('enrichment_id')}, {c('book_id')}, {c('batch')}, {c('type')},
                        {c('subject')}, {c('predicate')}, {c('object')}, {c('source_path')},
                        {c('content')}, {c('confidence')}, {c('weight')})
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
                    SELECT {c('path')}, {c('text')}, {c('language')}
                      FROM {t('fragment')}
                     WHERE {c('book_id')} = %s AND {c('indexable')}
                     ORDER BY {c('global_order')}
                    """,
                    (book_id,),
                )
                return cursor.fetchall()

    def fragments_with_order(self, book_id: int) -> list[tuple[str, int, int, str]]:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT {c('path')}, {c('global_order')}, {c('word_count')}, {c('text')}
                      FROM {t('fragment')}
                     WHERE {c('book_id')} = %s AND {c('indexable')}
                     ORDER BY {c('global_order')}
                    """,
                    (book_id,),
                )
                return cursor.fetchall()

    def affected_entities(self, book_ids: list[int]) -> set[str]:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT {c('subject')} FROM {t('assertion')}
                     WHERE {c('book_id')} = ANY(%s) AND {c('type')}='mencao'
                    UNION
                    SELECT {c('subject')} FROM {t('assertion')}
                     WHERE {c('book_id')} = ANY(%s) AND {c('type')}='relacao'
                    UNION
                    SELECT {c('object')} FROM {t('assertion')}
                     WHERE {c('book_id')} = ANY(%s) AND {c('type')}='relacao'
                       AND {c('object')} IS NOT NULL
                    """,
                    (book_ids, book_ids, book_ids),
                )
                return {row[0] for row in cursor.fetchall()}

    def mention_rows(self, entity_key: str) -> list[dict]:
        with connect() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""
                    SELECT a.{c('confidence')}, e.{c('tier')}, e.{c('model')},
                           a.{c('content')}, e.{c('provider')}, a.{c('source_path')},
                           a.{c('book_id')}
                      FROM {t('assertion')} a
                      JOIN {t('enrichment')} e ON e.id = a.{c('enrichment_id')}
                     WHERE a.{c('subject')} = %s AND a.{c('type')} = 'mencao'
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
                    SELECT a.{c('subject')}, a.{c('predicate')}, a.{c('object')},
                           a.{c('confidence')}, e.{c('tier')}, e.{c('model')},
                           a.{c('source_path')}, e.{c('provider')}
                      FROM {t('assertion')} a
                      JOIN {t('enrichment')} e ON e.id = a.{c('enrichment_id')}
                     WHERE a.{c('type')} = 'relacao'
                       AND (a.{c('subject')}, a.{c('predicate')}, a.{c('object')}) IN (
                           SELECT DISTINCT {c('subject')}, {c('predicate')}, {c('object')}
                             FROM {t('assertion')}
                            WHERE {c('book_id')} = ANY(%s) AND {c('type')} = 'relacao'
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
