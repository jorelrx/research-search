"""`acervo infra {start|stop|status|reset}` — the two databases' lifecycle."""
from __future__ import annotations

import argparse
from typing import Any

from infrastructure.config.settings import settings
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.qdrant.client import client
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)
from infrastructure.provisioning import lifecycle
from presentation.progress.rich_reporter import RichProgress


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser("infra", help="bring the acervo's infrastructure up/down")
    parser.add_argument("action", choices=["start", "stop", "status", "reset"],
                        help="start: brings up + provisions · stop: brings down · "
                             "status: health · reset: wipes everything")
    parser.set_defaults(func=run)


# Enough points to catch corruption that arrives in whole upsert
# batches, cheap enough to run on every health check.
_DENSE_SAMPLE = 256


def _status() -> int:
    # Probing happens under a spinner and prints afterwards: a service that is
    # down is discovered by timing out, which is exactly when the user needs a
    # sign of life.
    with RichProgress() as progress:
        progress.begin_stage("probing the services")
        try:
            services = lifecycle.status()
        finally:
            progress.end_stage()

    s = settings()
    print(f"  acervo version {s.acervo_version} · database {s.postgres_database} · "
          f"collections {s.fragments_collection}, {s.books_collection}")
    problems = 0
    for name, ok, detail in services:
        mark = "ok  " if ok else "DOWN"
        print(f"  {mark}  {name:9s}  {detail}")
        problems += 0 if ok else 1

    if problems == 0:
        with connect() as connection:
            books = connection.execute(f"SELECT count(*) FROM book").fetchone()[0]
            # Two totals because the destinations differ: Postgres keeps every
            # fragment, Qdrant only the indexable ones (see StoreVectors).
            # Comparing the raw total against Qdrant would flag a permanent
            # divergence in any acervo with a non-indexable fragment.
            # Since window-level indexing (N points per fragment), Qdrant
            # always has MORE points than indexable fragments, by
            # construction — each fragment becomes several windows. Only
            # `qd < indexable` is a real problem (points missing);
            # `qd > indexable` is the expected state.
            fragments_pg, indexable_pg = connection.execute(
                f"SELECT count(*), count(*) FILTER (WHERE indexable) "
                f"FROM fragment"
            ).fetchone()
        fragments_qd = client().count(collection_name=settings().fragments_collection).count

        print(f"\n  acervo: {books} books · {fragments_pg} fragments "
              f"({indexable_pg} indexable)")

        # The count above cannot see a zeroed dense vector: the point is
        # there and it answers every query with a low score instead of an
        # error. Sampling the vectors is the only way to notice, and the
        # index has died that way twice.
        zeroed, inspected = FragmentVectorRepository().zero_dense(
            limit=_DENSE_SAMPLE)
        if zeroed:
            print(f"  ! {zeroed} of {inspected} sampled points carry a dense "
                  "vector of zero norm - the semantic half of the search "
                  "is dead")
            print("    run:  GET /books   (per book), then  "
                  "POST /books/{id}/reindex")
        elif inspected:
            print(f"  dense: ok in {inspected} sampled points")

        if fragments_qd < indexable_pg:
            print(f"  ! divergence between stores: postgres={fragments_pg} "
                  f"(indexable={indexable_pg}) qdrant={fragments_qd}")
            print("    run:  GET /books   (shows per book)")
    else:
        print(f"\n  {problems} service(s) down. run:  acervo infra start")
    return 1 if problems else 0


def _reset() -> int:
    # The confirmation prompt runs BEFORE any live region: rich's redraw and a
    # blocking input() on the same terminal fight over the cursor.
    # The wipe removes the data directories, so it takes every acervo version
    # with it — not only ACERVO_VERSION. Say so: versions exist to be kept.
    print("This WIPES all data in the two databases — EVERY acervo version, "
          "not only the selected one — no way back.")
    if input('type "APAGAR" to confirm: ').strip() != "APAGAR":
        print("cancelled.")
        return 1
    with RichProgress() as progress:
        lifecycle.wipe(progress=progress)
        lifecycle.start(progress=progress)
    return 0


def run(args: argparse.Namespace) -> int:
    if args.action == "start":
        with RichProgress() as progress:
            lifecycle.start(progress=progress)
        return 0
    if args.action == "stop":
        with RichProgress() as progress:
            lifecycle.stop(progress=progress)
        return 0
    if args.action == "status":
        return _status()
    return _reset()
