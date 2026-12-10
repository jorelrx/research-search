"""The acervo over HTTP.

One process holds one BGE-M3 and, if it holds the version's worker lock, one
worker thread. Handlers are `def`, not `async def`: Starlette offloads sync
handlers to a threadpool on its own, and torch blocks regardless — an
`async def` here would stall the event loop and take the SSE stream down with
it.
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
from infrastructure.persistence.postgres.worker_lock import WorkerLock
from presentation import container as composition
from presentation.api.growth_clock import GrowthClock
from presentation.api.registry import JobRegistry
from presentation.api.routers import (
    annotations, books, concepts, discovery, fragments, graph, growth, gutendex,
    health, improvements, ingestion, jobs, relations, search,
    search_config,
)

logger = logging.getLogger(__name__)


STANDBY = "standby (another process holds the worker lock)"


def _start_worker(state) -> None:
    """Runs the worker only in the process holding the version's worker lock.

    `recover()` requeues every `running` job of the version, which is right
    for a process that died and wrong for one still alive: a second process
    on the same ACERVO_VERSION would steal its job. Without the lock this
    process still serves reads and enqueues; whoever holds it claims."""
    from presentation.api.handlers import build_handlers
    from presentation.api.worker import JobWorker

    state.worker = None
    state.worker_lock = WorkerLock()
    if not state.worker_lock.acquire():
        state.worker_status = STANDBY
        logger.warning(
            "another acervo-api holds the worker lock of version %s: this "
            "process serves reads and enqueues jobs, but runs none and "
            "requeues nothing", settings().acervo_version)
        return
    worker = JobWorker(state.jobs, state.registry, build_handlers(state.container))
    # Whatever was running when the process died goes back in the queue before
    # the loop starts, so a restart resumes rather than stranding work.
    worker.recover()
    worker.start()
    state.worker = worker
    state.worker_status = "running"


def _start_clock(state) -> None:
    """The daily growth clock lives where the worker does: a standby process
    enqueueing the day's cycle would race the owner for nothing. A container
    without growth settings (a test double) has no clock."""
    state.growth_clock = None
    store = getattr(state.container, "growth_settings", None)
    if state.worker is None or store is None:
        return
    state.growth_clock = GrowthClock(store, state.jobs)
    state.growth_clock.start()


def _warm_up(state) -> None:
    """Loads the models before the API takes a request: one query through the
    embedder, and with `PRELOAD_RERANKER` one pair through the cross-encoder.
    Blocking on purpose (~15-25 s): the first search should not pay for the
    load. A failure is logged and the startup goes on, cold."""
    s = settings()
    if s.preload_reranker:
        shared = getattr(getattr(state, "container", None), "reranker", None)
        if shared is not None:
            state.reranker = shared()
        else:
            from infrastructure.embeddings.bge_reranker import BgeReranker
            state.reranker = BgeReranker()
    if not s.warmup:
        return
    model = getattr(getattr(state, "container", None), "embedding_model", None)
    for name, warm in (("embedder", model and (lambda: model.encode_query("warm-up"))),
                       ("reranker", state.reranker and (
                           lambda: state.reranker.score("warm-up", ["warm-up"])))):
        if not warm:
            continue
        try:
            warm()
        except Exception as exc:                                  # noqa: BLE001
            logger.warning("warm-up failed (%s): %s", name, exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.container = composition.build()
    app.state.jobs = JobRepository()
    app.state.registry = JobRegistry()
    app.state.reranker = None

    _warm_up(app.state)
    _start_worker(app.state)
    _start_clock(app.state)

    try:
        yield
    finally:
        if app.state.growth_clock is not None:
            app.state.growth_clock.stop()
        if app.state.worker is not None:
            app.state.worker.stop()
        app.state.worker_lock.release()
        close_pool()


app = FastAPI(
    title="acervo",
    summary=("A semantic library of public-domain books. No LLM on the read path; "
             "nothing an LLM produced is stored without a literal quote "
             "verified by code."),
    version="3.0.0",
    lifespan=lifespan,
)

app.include_router(health.router)
app.include_router(search.router)
app.include_router(search_config.router)
app.include_router(discovery.router)
app.include_router(gutendex.router)
app.include_router(books.router)
app.include_router(fragments.router)
app.include_router(ingestion.router)
app.include_router(graph.router)
app.include_router(annotations.router)
app.include_router(relations.router)
app.include_router(concepts.router)
app.include_router(growth.router)
app.include_router(improvements.router)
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
