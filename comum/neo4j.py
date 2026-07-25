"""Conexão com o Neo4j. Só conecta."""
from __future__ import annotations

from neo4j import Driver, GraphDatabase

from . import config

_driver: Driver | None = None


def driver() -> Driver:
    global _driver
    if _driver is None:
        _driver = GraphDatabase.driver(
            config.NEO4J_URI, auth=(config.NEO4J_USUARIO, config.NEO4J_SENHA)
        )
    return _driver


def disponivel() -> tuple[bool, str]:
    try:
        with driver().session() as sessao:
            sessao.run("RETURN 1").consume()
        return True, "conectado"
    except Exception as erro:                                      # noqa: BLE001
        return False, str(erro).strip().splitlines()[0]
