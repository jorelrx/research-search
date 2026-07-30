"""Applies the Postgres schema. Idempotent."""
from __future__ import annotations

from pathlib import Path

from infrastructure.persistence.postgres.connection import connect

_HERE = Path(__file__).resolve().parent


def apply_postgres_schema() -> None:
    sql = (Path(__file__).resolve().parents[1] / "persistence" / "postgres" / "schema.sql"
           ).read_text(encoding="utf-8")
    with connect() as connection:
        connection.execute(sql)
