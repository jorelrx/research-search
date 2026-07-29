"""`acervo infra {start|stop|status|reset}` — the three databases' lifecycle."""
from __future__ import annotations

import argparse
from typing import Any

from infrastructure.config.settings import settings
from infrastructure.persistence.legacy_names import column as c
from infrastructure.persistence.legacy_names import table as t
from infrastructure.persistence.neo4j.driver import driver
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.qdrant.client import client
from infrastructure.provisioning import lifecycle


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser("infra", help="bring the acervo's infrastructure up/down")
    parser.add_argument("action", choices=["start", "stop", "status", "reset"],
                        help="start: brings up + provisions · stop: brings down · "
                             "status: health · reset: wipes everything")
    parser.set_defaults(func=run)


def _status() -> int:
    problems = 0
    for name, ok, detail in lifecycle.status():
        mark = "ok  " if ok else "DOWN"
        print(f"  {mark}  {name:9s}  {detail}")
        problems += 0 if ok else 1

    if problems == 0:
        with connect() as connection:
            books = connection.execute(f"SELECT count(*) FROM {t('book')}").fetchone()[0]
            # Two totals because the destinations differ: Neo4j gets every
            # fragment, Qdrant only the indexable ones (see StoreVectors).
            # Comparing the raw total against Qdrant would flag a permanent
            # divergence in any acervo with a non-indexable fragment.
            # Since window-level indexing (N points per fragment), Qdrant
            # always has MORE points than indexable fragments, by
            # construction — each fragment becomes several windows. Only
            # `qd < indexable` is a real problem (points missing);
            # `qd > indexable` is the expected state.
            fragments_pg, indexable_pg = connection.execute(
                f"SELECT count(*), count(*) FILTER (WHERE {c('indexable')}) "
                f"FROM {t('fragment')}"
            ).fetchone()
        fragments_qd = client().count(collection_name=settings().fragments_collection).count
        with driver().session() as session:
            fragments_neo = session.run(
                "MATCH (f:Fragmento) RETURN count(f) AS n"
            ).single()["n"]

        print(f"\n  acervo: {books} books · {fragments_pg} fragments "
              f"({indexable_pg} indexable)")
        if fragments_qd < indexable_pg or fragments_pg != fragments_neo:
            print(f"  ! divergence between stores: postgres={fragments_pg} "
                  f"(indexable={indexable_pg}) qdrant={fragments_qd} "
                  f"neo4j={fragments_neo}")
            print("    run:  acervo list   (shows per book)")
    else:
        print(f"\n  {problems} service(s) down. run:  acervo infra start")
    return 1 if problems else 0


def _reset() -> int:
    print("This WIPES all data in the three databases, no way back.")
    if input('type "APAGAR" to confirm: ').strip() != "APAGAR":
        print("cancelled.")
        return 1
    lifecycle.wipe()
    lifecycle.start()
    return 0


def run(args: argparse.Namespace) -> int:
    if args.action == "start":
        lifecycle.start()
        return 0
    if args.action == "stop":
        lifecycle.stop()
        return 0
    if args.action == "status":
        return _status()
    return _reset()
