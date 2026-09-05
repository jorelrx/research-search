"""Applies the Postgres schema. Idempotent."""
from __future__ import annotations

import re
from pathlib import Path

from infrastructure.persistence.postgres.connection import connect

_SCHEMA_PATH = (Path(__file__).resolve().parents[1] / "persistence"
                / "postgres" / "schema.sql")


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
