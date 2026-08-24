"""`acervo list` — shows the current acervo."""
from __future__ import annotations

import argparse
from typing import Any

from qdrant_client import models

from infrastructure.config.settings import settings
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.qdrant.client import client
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)
from presentation.progress.rich_reporter import RichProgress

# Two failed upsert batches' worth. The corruption arrives in whole batches of
# `_UPSERT_BATCH`, so a sample this size catches it without reading 1024 floats
# per point for the whole acervo every time the table is drawn.
_DENSE_SAMPLE = 64


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser("list", help="show the current acervo")
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    with connect() as connection:
        rows = connection.execute(
            f"""
            SELECT l.id, l.title, l.coverage,
                   count(f.path) AS fragments,
                   count(f.path) FILTER (WHERE f.indexable) AS indexable_fragments,
                   coalesce(i.stage, 'no ingestion') AS stage
              FROM book l
              LEFT JOIN fragment f ON f.book_id = l.id
              LEFT JOIN ingestion i ON i.book_id = l.id
             GROUP BY l.id, l.title, l.coverage, i.stage
             ORDER BY l.id
            """
        ).fetchall()
    if not rows:
        print('acervo empty. run:  acervo discover "<term>"')
        return 0

    # `pg` counts every fragment, `idx` counts only the indexable ones — the
    # only ones StoreVectors sends to Qdrant. Comparing `pg` against Qdrant
    # would flag "partial" forever on any book with at least one
    # non-indexable fragment, with no defect. Since window-level indexing
    # (N points per fragment), `qd` is always LARGER than `idx` by
    # construction — each indexable fragment becomes several points. Only
    # `qd < idx` signals a real problem. Counts are gathered first, table
    # printed after: each book costs one Qdrant count, and printing rows into
    # a live region interleaves badly.
    lines = []
    vectors = FragmentVectorRepository()
    with RichProgress() as progress:
        progress.begin_stage("counting fragments per book in Qdrant", total=len(rows))
        try:
            for book_id, title, coverage, fragments_pg, indexable_pg, stage in rows:
                fragments_qd = client().count(
                    collection_name=settings().fragments_collection,
                    count_filter=models.Filter(must=[
                        models.FieldCondition(
                            key="book_id", match=models.MatchValue(value=book_id))
                    ]),
                ).count

                # A zeroed dense vector is invisible to every count above: the
                # point is there, the payload is right, the total adds up.
                # Only reading the vector shows it, and it has silently killed
                # the index twice.
                zeroed, inspected = vectors.zero_dense(book_id, limit=_DENSE_SAMPLE)
                if not inspected:
                    dense = "—"
                elif zeroed == 0:
                    dense = "ok"
                elif zeroed == inspected:
                    dense = "DEAD"
                else:
                    dense = f"{zeroed}/{inspected}"

                displayed_stage = stage
                if stage == "completed" and fragments_qd < indexable_pg:
                    displayed_stage = "partial"
                if zeroed:
                    displayed_stage = "corrupt"
                lines.append(f" {book_id:>7}  {title[:40]:40s} {coverage or 0:>6.1%} "
                              f"{fragments_pg:>6} {indexable_pg:>6} {fragments_qd:>6} "
                              f"{dense:>7}  {displayed_stage}")
                progress.advance()
        finally:
            progress.end_stage()

    print(f"\n {'id':>7}  {'title':40s} {'cov':>6s} {'pg':>6s} {'idx':>6s} "
          f"{'qd':>6s} {'dense':>7s}  stage")
    for line in lines:
        print(line)
    print()
    return 0
