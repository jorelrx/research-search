"""Neo4j connection. Connects, nothing else."""
from __future__ import annotations

from neo4j import Driver, GraphDatabase

from infrastructure.config.settings import settings

_driver: Driver | None = None


def driver() -> Driver:
    global _driver
    if _driver is None:
        s = settings()
        _driver = GraphDatabase.driver(s.neo4j_uri, auth=(s.neo4j_user, s.neo4j_password))
    return _driver


def available() -> tuple[bool, str]:
    try:
        with driver().session() as session:
            session.run("RETURN 1").consume()
        return True, "connected"
    except Exception as error:                                      # noqa: BLE001
        return False, (str(error).strip().splitlines() or [type(error).__name__])[0]
