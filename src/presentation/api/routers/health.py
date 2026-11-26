"""Is the acervo answerable right now, and is its index intact.

The dense sample is here rather than in a separate endpoint because a zeroed
index is exactly the failure that keeps every other check green: the points
exist, the counts add up, and the search answers the wrong passage with
confidence.
"""
from __future__ import annotations

from fastapi import APIRouter, Request, Response

from infrastructure.config.settings import settings
from infrastructure.persistence.neo4j.driver import available as neo4j_available
from infrastructure.persistence.postgres.connection import available as postgres_available
from infrastructure.persistence.qdrant.client import available as qdrant_available
from infrastructure.persistence.qdrant.repositories.book_vector_repository import (
    BookVectorRepository,
)
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)

router = APIRouter(tags=["health"])

_SAMPLE = 256


def _verdict(zeroed: int, inspected: int) -> str:
    if inspected == 0:
        return "empty"
    if zeroed == 0:
        return "ok"
    if zeroed == inspected:
        return "DEAD"
    return f"{zeroed}/{inspected}"


def _dense_sample() -> dict:
    """Sampled, not swept — a sweep over both collections is a test's job
    (`tests/test_dense_integrity_live.py`), not a health check's."""
    try:
        return {
            "fragments": _verdict(*FragmentVectorRepository().zero_dense(limit=_SAMPLE)),
            "books": _verdict(*BookVectorRepository().zero_dense(limit=_SAMPLE)),
        }
    except Exception as error:                                     # noqa: BLE001
        return {"error": str(error)}


@router.get("/health")
def health(request: Request, response: Response) -> dict:
    postgres_ok, postgres_detail = postgres_available()
    qdrant_ok, qdrant_detail = qdrant_available()
    # Neo4j is derived: with it down the search still answers, so it reports
    # but never changes the status code.
    neo4j_ok, neo4j_detail = neo4j_available()
    if not (postgres_ok and qdrant_ok):
        response.status_code = 503

    # `getattr` rather than direct access: without the lifespan — which is how
    # every fake-based test builds its client — app.state holds none of this,
    # and a health check that raises is worse than one that says "not loaded".
    state = request.app.state
    # Loaded means the weights are in memory, not that a container exists:
    # `BgeM3`/`BgeReranker` load on first use (the lifespan warms them).
    model = getattr(getattr(state, "container", None), "embedding_model", None)
    embedder_loaded = model is not None and getattr(model, "loaded", True)
    reranker = getattr(state, "reranker", None)
    reranker_loaded = reranker is not None and getattr(reranker, "loaded", True)
    worker = getattr(state, "worker", None)

    s = settings()
    return {
        # Which acervo this process serves: each ACERVO_VERSION has its own
        # database and collections, so two processes may answer differently.
        "acervo": {
            "version": s.acervo_version,
            "database": s.postgres_database,
            "collections": {"fragments": s.fragments_collection,
                            "books": s.books_collection},
        },
        "postgres": {"ok": postgres_ok, "detail": postgres_detail},
        "qdrant": {"ok": qdrant_ok, "detail": qdrant_detail},
        "neo4j": {"ok": neo4j_ok, "detail": neo4j_detail},
        "models": {
            "embedder": "loaded" if embedder_loaded else "not loaded",
            # Deferred by design: it costs ~2GB most requests never use, so the
            # first `rerank=true` pays for it.
            "reranker": "loaded" if reranker_loaded else "deferred",
        },
        # "standby" when another process on this version holds the worker
        # lock: this one enqueues, that one runs.
        "worker": getattr(state, "worker_status", None)
                  or ("running" if worker is not None else "not started"),
        "dense": _dense_sample() if (postgres_ok and qdrant_ok) else {},
    }
