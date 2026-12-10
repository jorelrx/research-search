"""A throwaway acervo for the live tests that write: create it, drop it.

    $env:ACERVO_VERSION = '0.0.98'
    python tools/test_instance.py up      # database acervo_v0_0_98, schema, collections
    python -m pytest -q -m live tests/test_concepts_isolated_live.py
    python tools/test_instance.py down    # DROP DATABASE ... WITH (FORCE), collections, graph

The version comes from `ACERVO_VERSION`, like every process of the acervo, and
only `0.0.*` is accepted: the real acervos (1.0, 1.0.1, 1.1.0, 1.2.0) are refused
with exit 2 before any connection opens. `down` drops the version's database,
its Qdrant collections, the Neo4j nodes carrying its `v`, its growth gold
directory (`dados/gold/<version>`) and the proposal mirror a rehearsal wrote
for it (`dados/melhorias/<version>`; `docs/melhorias` is never touched).
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

THROWAWAY_PREFIX = "0.0."


def _up() -> None:
    from infrastructure.provisioning.lifecycle import provision
    from shared.contracts.progress import NullProgress

    class _Notes(NullProgress):
        def note(self, text: str) -> None:
            print(text)

    provision(_Notes())


def _down() -> None:
    import psycopg
    from psycopg import sql as pgsql

    from infrastructure.config.settings import settings
    from infrastructure.persistence.postgres.connection import close_pool
    from infrastructure.persistence.qdrant.client import client

    s = settings()
    close_pool()
    with psycopg.connect(s.postgres_admin_dsn, autocommit=True,
                         connect_timeout=10) as admin:
        admin.execute(pgsql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
            pgsql.Identifier(s.postgres_database)))
    qd = client()
    for name in (s.fragments_collection, s.books_collection, s.concepts_collection,
                 s.claims_collection):
        if qd.collection_exists(name):
            qd.delete_collection(name)
    try:
        from infrastructure.persistence.neo4j.driver import driver
        with driver().session() as session:
            session.run("MATCH (n {v: $v}) CALL (n) { DETACH DELETE n }"
                        " IN TRANSACTIONS OF 1000 ROWS", v=s.acervo_version).consume()
    except Exception as exc:                                      # noqa: BLE001
        print(f"neo4j: nodes of {s.acervo_version} not removed ({exc})", file=sys.stderr)
    # The growth gold generated for this version's books, and the proposal
    # mirror a rehearsal wrote for it (never `docs/melhorias`).
    shutil.rmtree(s.data_dir / "gold" / s.acervo_version, ignore_errors=True)
    shutil.rmtree(s.data_dir / "melhorias" / s.acervo_version, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create or drop a throwaway acervo.")
    parser.add_argument("command", choices=("up", "down"))
    args = parser.parse_args(argv)

    from infrastructure.config.settings import settings
    version = settings().acervo_version
    if not version.startswith(THROWAWAY_PREFIX):
        print(f"refusing ACERVO_VERSION={version!r}: only throwaway "
              f"{THROWAWAY_PREFIX}* acervos are created or dropped here",
              file=sys.stderr)
        return 2
    (_up if args.command == "up" else _down)()
    print(f"{args.command}: acervo {version} ({settings().postgres_database})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
