"""Projecting the mind twice must give the same graph, and leave the
structure and the echoes alone.

Reads real data (the code's own version, read-only) and writes only to a
throwaway graph version: two annotated books are linked into it, then the
mind is projected over them twice.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from infrastructure.config.settings import ACERVO_VERSION as _DATA_VERSION  # noqa: E402
_GRAPH_VERSION = "0.0.95"

_LABELS = ("Book", "Division", "Fragment", "Concept", "Claim", "Author")
_TYPES = ("ECHOES", "HAS_DIVISION", "HAS_FRAGMENT", "WROTE", "STATES", "DISCUSSES",
          "ABOUT", "SPOKEN_BY", "BROADER", "RELATED", "AGREES", "OPPOSES",
          "REFINES", "ANSWERS")


@pytest.fixture
def stack(monkeypatch):
    from infrastructure.config import settings as config
    from infrastructure.persistence.neo4j.driver import available, driver
    from infrastructure.persistence.postgres.connection import close_pool

    ok, detail = available()
    if not ok:
        pytest.skip(f"no Neo4j: {detail}")
    monkeypatch.setenv("ACERVO_VERSION", _DATA_VERSION)
    close_pool()
    config.settings.cache_clear()

    def wipe() -> None:
        with driver().session() as session:
            session.run("MATCH (n {v: $v}) DETACH DELETE n", v=_GRAPH_VERSION).consume()

    try:
        yield wipe
    finally:
        try:
            wipe()
        except Exception:                                          # noqa: BLE001
            pass
        close_pool()
        monkeypatch.delenv("ACERVO_VERSION")
        config.settings.cache_clear()


def _census() -> dict:
    from infrastructure.persistence.neo4j.driver import driver
    out = {}
    with driver().session() as session:
        for label in _LABELS:
            out[label] = session.run(
                f"MATCH (n:{label} {{v: $v}}) RETURN count(n) AS n",
                v=_GRAPH_VERSION).single()["n"]
        for kind in _TYPES:
            out[kind] = session.run(
                f"MATCH ({{v: $v}})-[r:{kind}]->({{v: $v}}) RETURN count(r) AS n",
                v=_GRAPH_VERSION).single()["n"]
    return out


def test_projection_is_derivable(stack) -> None:
    from application.thoughts.link_echoes import LinkEchoes
    from application.thoughts.project_mind import ProjectMind
    from infrastructure.config.settings import settings
    from infrastructure.persistence.neo4j.repositories.graph_repository import (
        GraphRepository,
    )
    from infrastructure.persistence.postgres.connection import connect
    from infrastructure.persistence.postgres.repositories.book_repository import (
        BookRepository,
    )
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )
    from infrastructure.persistence.postgres.repositories.relation_repository import (
        RelationRepository,
    )
    from infrastructure.persistence.qdrant.repositories.echo_source import (
        QdrantEchoSource,
    )

    wipe = stack
    s = settings()
    try:
        with connect() as connection:
            ids = [r[0] for r in connection.execute(
                "SELECT book_id FROM claim GROUP BY book_id"
                " ORDER BY count(*) DESC, book_id LIMIT 2").fetchall()]
    except Exception as error:                                     # noqa: BLE001
        pytest.skip(f"no Postgres for {_DATA_VERSION}: {error}")
    if len(ids) < 2:
        pytest.skip(f"fewer than two annotated books in {_DATA_VERSION}")

    graph = GraphRepository(_GRAPH_VERSION)
    graph.apply_constraints()
    wipe()
    link = LinkEchoes(
        fragments=FragmentRepository(), books=BookRepository(),
        source=QdrantEchoSource(), graph=graph,
        k=s.echo_k, min_score=s.echo_min_score, min_words=s.echo_min_words)
    for book_id in ids:
        link(book_id)
    before = _census()

    project = ProjectMind(source=RelationRepository(), writer=graph)
    first = project()
    once = _census()
    second = project()
    twice = _census()

    assert first == second
    assert once == twice
    for kind in ("Book", "Division", "Fragment", "ECHOES", "HAS_DIVISION",
                 "HAS_FRAGMENT"):
        assert twice[kind] == before[kind], kind
    # Not vacuous: the two books' claims landed on their fragments.
    assert twice["STATES"] > 0 and twice["ABOUT"] > 0 and twice["SPOKEN_BY"] > 0
    assert twice["WROTE"] >= 2
