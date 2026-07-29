"""`acervo list` — shows the current acervo."""
from __future__ import annotations

import argparse
from typing import Any

from qdrant_client import models

from infrastructure.config.settings import settings
from infrastructure.persistence.legacy_names import column as c
from infrastructure.persistence.legacy_names import table as t
from infrastructure.persistence.neo4j.driver import driver
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.qdrant.client import client


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser("list", help="show the current acervo")
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    with connect() as connection:
        rows = connection.execute(
            f"""
            SELECT l.id, l.{c('title')}, l.{c('coverage')},
                   count(f.{c('path')}) AS fragments,
                   count(f.{c('path')}) FILTER (WHERE f.{c('indexable')}) AS indexable_fragments,
                   coalesce(i.{c('stage')}, 'no ingestion') AS stage
              FROM {t('book')} l
              LEFT JOIN {t('fragment')} f ON f.{c('book_id')} = l.id
              LEFT JOIN {t('ingestion')} i ON i.{c('book_id')} = l.id
             GROUP BY l.id, l.{c('title')}, l.{c('coverage')}, i.{c('stage')}
             ORDER BY l.id
            """
        ).fetchall()
    if not rows:
        print('acervo empty. run:  acervo discover "<term>"')
        return 0

    print(f"\n {'id':>7}  {'title':40s} {'cov':>6s} {'pg':>6s} {'idx':>6s} "
          f"{'qd':>6s} {'neo':>6s}  stage")
    # `pg` counts every fragment (that is the total Neo4j has to match),
    # `idx` counts only the indexable ones — the only ones StoreVectors sends
    # to Qdrant. Comparing `pg` against Qdrant would flag "partial" forever
    # on any book with at least one non-indexable fragment, with no defect.
    # Since window-level indexing (N points per fragment), `qd` is always
    # LARGER than `idx` by construction — each indexable fragment becomes
    # several points. Only `qd < idx` signals a real problem.
    for book_id, title, coverage, fragments_pg, indexable_pg, stage in rows:
        fragments_qd = client().count(
            collection_name=settings().fragments_collection,
            count_filter=models.Filter(must=[
                models.FieldCondition(key="book_id", match=models.MatchValue(value=book_id))
            ]),
        ).count
        with driver().session() as session:
            fragments_neo = session.run(
                "MATCH (f:Fragmento {livro_id: $id}) RETURN count(f) AS n", id=book_id
            ).single()["n"]

        displayed_stage = stage
        if stage == "concluido" and (fragments_qd < indexable_pg
                                      or fragments_pg != fragments_neo):
            displayed_stage = "partial"
        print(f" {book_id:>7}  {title[:40]:40s} {coverage or 0:>6.1%} "
              f"{fragments_pg:>6} {indexable_pg:>6} {fragments_qd:>6} "
              f"{fragments_neo:>6}  {displayed_stage}")
    print()
    return 0
