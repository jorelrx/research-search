"""Applies the Postgres schema and the Neo4j constraints. Idempotent."""
from __future__ import annotations

from pathlib import Path

from infrastructure.persistence.neo4j.driver import driver
from infrastructure.persistence.postgres.connection import connect

_HERE = Path(__file__).resolve().parent


def apply_postgres_schema() -> None:
    sql = (Path(__file__).resolve().parents[1] / "persistence" / "postgres" / "schema.sql"
           ).read_text(encoding="utf-8")
    with connect() as connection:
        connection.execute(sql)


def apply_neo4j_constraints() -> None:
    cypher = (Path(__file__).resolve().parents[1] / "persistence" / "neo4j" / "constraints.cypher"
              ).read_text(encoding="utf-8")
    with driver().session() as session:
        for statement in [s.strip() for s in cypher.split(";") if s.strip()]:
            session.run(statement).consume()
