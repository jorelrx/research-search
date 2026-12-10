"""Access to the objects the lifespan built.

Everything expensive — the container, the embedding model inside it, the job
store, the registry — is built once at startup and read from `app.state` here.
Nothing in this module constructs anything except the reranker, which is
deliberately deferred.
"""
from __future__ import annotations

import threading

from fastapi import Request

_reranker_lock = threading.Lock()


def get_container(request: Request):
    return request.app.state.container


def get_jobs(request: Request):
    return request.app.state.jobs


def get_registry(request: Request):
    return request.app.state.registry


def get_reranker(request: Request):
    """Loaded on the first request that asks for it, then cached.

    Loading at boot costs ~2GB that most requests never use; loading per
    request costs ~20s every time. The lock stops two concurrent first
    requests from loading it twice. It is the container's one cross-encoder
    (shared with the gap analysis), so only one is ever in memory.
    """
    state = request.app.state
    if state.reranker is None:
        with _reranker_lock:
            if state.reranker is None:
                shared = getattr(state.container, "reranker", None)
                if shared is not None:
                    state.reranker = shared()
                else:
                    from infrastructure.embeddings.bge_reranker import BgeReranker
                    state.reranker = BgeReranker()
    return state.reranker
