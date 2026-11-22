"""Rebuilding the graph must produce the same graph.

This is the property the spec leans on to justify a third store: nothing in
Neo4j is a source of truth, so losing it costs index queries and no data. If
this test fails, that argument fails with it.

Reads real data (Postgres + Qdrant of the code's own version, the development
acervo, read-only) but writes only to a throwaway graph version, so the real
graphs are never touched.
"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from infrastructure.config.settings import ACERVO_VERSION as _DATA_VERSION  # noqa: E402
_GRAPH_VERSION = "0.0.96"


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
            session.run("MATCH (n {v: $v}) DETACH DELETE n",
                        v=_GRAPH_VERSION).consume()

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


def test_rebuild_from_scratch_reproduces_the_graph(stack) -> None:
    from application.thoughts.link_echoes import LinkEchoes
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
    from infrastructure.persistence.qdrant.repositories.echo_source import (
        QdrantEchoSource,
    )

    wipe = stack
    s = settings()
    assert s.acervo_version == _DATA_VERSION
    try:
        with connect() as connection:
            # The two books with most indexable fragments: the likeliest pair
            # to echo each other, so the comparison below is not vacuous.
            ids = [r[0] for r in connection.execute(
                "SELECT book_id FROM fragment WHERE indexable "
                "GROUP BY book_id ORDER BY count(*) DESC, book_id LIMIT 2"
            ).fetchall()]
    except Exception as error:                                     # noqa: BLE001
        pytest.skip(f"no Postgres for {_DATA_VERSION}: {error}")
    if len(ids) < 2:
        pytest.skip(f"fewer than two books ingested in {_DATA_VERSION}")

    graph = GraphRepository(_GRAPH_VERSION)
    graph.apply_constraints()
    wipe()
    link = LinkEchoes(
        fragments=FragmentRepository(), books=BookRepository(),
        source=QdrantEchoSource(), graph=graph,
        k=s.echo_k, min_score=s.echo_min_score, min_words=s.echo_min_words)

    def build_and_snapshot():
        for book_id in ids:
            link(book_id)
        edges = {b: sorted((e.src_key, e.dst_key, round(e.score, 5))
                           for e in graph.for_book(b, limit=100_000))
                 for b in ids}
        return graph.counts(), edges

    first_counts, first_edges = build_and_snapshot()
    if first_counts["echoes"] == 0 or not any(first_edges.values()):
        pytest.skip(f"books {ids} produced no echo: nothing to compare")

    wipe()
    assert graph.counts() == {"fragments": 0, "echoes": 0}

    second_counts, second_edges = build_and_snapshot()
    assert second_counts == first_counts
    assert second_edges == first_edges
