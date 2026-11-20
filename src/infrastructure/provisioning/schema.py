"""Applies the Postgres schema and the Neo4j constraints. Idempotent."""
from __future__ import annotations

import re
from pathlib import Path

import psycopg
from psycopg import sql as pgsql

from infrastructure.config.settings import settings
from infrastructure.persistence.neo4j.driver import driver
from infrastructure.persistence.postgres.connection import connect

_SCHEMA_PATH = (Path(__file__).resolve().parents[1] / "persistence"
                / "postgres" / "schema.sql")

_CONSTRAINTS_PATH = (Path(__file__).resolve().parents[1] / "persistence"
                     / "neo4j" / "constraints.cypher")


def ensure_database() -> bool:
    """Creates this acervo version's database when the server has none.

    Each ACERVO_VERSION lives in its own database, so a new version starts
    from an empty one and never touches an older version's data. Returns
    True when it had to create it. CREATE DATABASE cannot run inside a
    transaction, nor against the database it creates — hence the maintenance
    database and autocommit.
    """
    s = settings()
    with psycopg.connect(s.postgres_admin_dsn, autocommit=True,
                         connect_timeout=10) as admin:
        exists = admin.execute("SELECT 1 FROM pg_database WHERE datname = %s",
                               (s.postgres_database,)).fetchone()
        if exists:
            return False
        admin.execute(pgsql.SQL("CREATE DATABASE {}").format(
            pgsql.Identifier(s.postgres_database)))
    return True


def apply_postgres_schema() -> None:
    sql = _SCHEMA_PATH.read_text(encoding="utf-8")
    target = re.search(
        r"INSERT INTO schema_version \(version\) VALUES \('([^']+)'\)", sql).group(1)
    with connect() as connection:
        has_table = connection.execute(
            "SELECT to_regclass('schema_version')").fetchone()[0]
        if has_table:
            rows = connection.execute("SELECT version FROM schema_version").fetchall()
            existing = {row[0] for row in rows}
            if existing and existing != {target}:
                raise RuntimeError(
                    f"Postgres already has schema_version {sorted(existing)}, "
                    f"but this codebase expects {target!r}. This schema has no "
                    f"migrations (\"Reset, não migração\") — run "
                    f"`acervo infra reset` to wipe and reapply {target} cleanly. "
                    f"Refusing to touch a database on the wrong version."
                )
        connection.execute(sql)


def apply_neo4j_constraints() -> None:
    """Creates the versioned uniqueness constraints. Idempotent (IF NOT EXISTS).

    Every node carries `v`, the acervo version, so the constraints are
    composite on (v, ...): one Neo4j serves every version without collisions.
    """
    text = _CONSTRAINTS_PATH.read_text(encoding="utf-8")
    statements = [part.strip() for part in text.split(";") if part.strip()]
    with driver().session() as session:
        for statement in statements:
            session.run(statement).consume()
