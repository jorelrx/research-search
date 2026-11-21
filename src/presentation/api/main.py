"""The acervo over HTTP.

One process holds one BGE-M3 and one worker thread. Handlers are `def`, not
`async def`: Starlette offloads sync handlers to a threadpool on its own, and
torch blocks regardless — an `async def` here would stall the event loop and
take the SSE stream down with it.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from neo4j.exceptions import ServiceUnavailable, SessionExpired
from qdrant_client.http.exceptions import ResponseHandlingException

from infrastructure.config.settings import settings
from infrastructure.persistence.postgres.connection import close_pool
from infrastructure.persistence.postgres.repositories.job_repository import (
    JobRepository,
)
from presentation import container as composition
from presentation.api.registry import JobRegistry
from presentation.api.routers import (
    annotations, books, discovery, fragments, graph, gutendex, health, ingestion, jobs,
    search,
)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.container = composition.build()
    app.state.jobs = JobRepository()
    app.state.registry = JobRegistry()
    app.state.reranker = None

    if settings().preload_reranker:
        from infrastructure.embeddings.bge_reranker import BgeReranker
        app.state.reranker = BgeReranker()

    from presentation.api.worker import JobWorker
    from presentation.api.handlers import build_handlers

    worker = JobWorker(app.state.jobs, app.state.registry,
                       build_handlers(app.state.container))
    # Whatever was running when the process died goes back in the queue before
    # the loop starts, so a restart resumes rather than stranding work.
    worker.recover()
    worker.start()
    app.state.worker = worker

    try:
        yield
    finally:
        worker.stop()
        close_pool()


app = FastAPI(
    title="acervo",
    summary="A semantic library of public-domain books. No LLM anywhere.",
    version="3.0.0",
    lifespan=lifespan,
)

app.include_router(health.router)
app.include_router(search.router)
app.include_router(discovery.router)
app.include_router(gutendex.router)
app.include_router(books.router)
app.include_router(fragments.router)
app.include_router(ingestion.router)
app.include_router(graph.router)
app.include_router(annotations.router)
app.include_router(jobs.router)


# A store being unreachable is not this process's bug, and every route below
# `/search` has no bespoke handling for it — a dropped Postgres or Qdrant
# connection would otherwise surface as a bare 500 with a stack trace.
# `/search` is deliberately excluded from this net: `SearchAcervo` already
# degrades per strategy and turns a total wipe-out into its own 503 with
# partial-failure warnings (see `routers/search.py`), which is strictly more
# useful than the generic message below and must not be replaced by it.
@app.exception_handler(psycopg.OperationalError)
async def _postgres_unavailable(request: Request,
                                exc: psycopg.OperationalError) -> JSONResponse:
    logger.warning("Postgres unreachable during %s: %s", request.url.path, exc)
    return JSONResponse(status_code=503, content={
        "detail": "Postgres is unreachable",
        "warnings": [str(exc).strip().splitlines()[0]],
    })


@app.exception_handler(ResponseHandlingException)
async def _qdrant_unavailable(request: Request,
                              exc: ResponseHandlingException) -> JSONResponse:
    logger.warning("Qdrant unreachable during %s: %s", request.url.path, exc)
    return JSONResponse(status_code=503, content={
        "detail": "Qdrant is unreachable",
        "warnings": [str(exc).strip().splitlines()[0]],
    })


@app.exception_handler(ServiceUnavailable)
@app.exception_handler(SessionExpired)
async def _neo4j_unavailable(request: Request, exc: Exception) -> JSONResponse:
    """The graph is derived, so an outage costs the graph routes and nothing
    else — but those routes still owe the caller a 503, not a 500."""
    logger.warning("Neo4j unreachable during %s: %s", request.url.path, exc)
    return JSONResponse(status_code=503, content={
        "detail": "Neo4j is unreachable",
        "warnings": [(str(exc).strip().splitlines() or [type(exc).__name__])[0]],
    })


def serve() -> None:
    """Console script `acervo-api`. Binds 127.0.0.1 — there is no auth."""
    import uvicorn
    uvicorn.run(app, host=settings().api_host, port=settings().api_port)
