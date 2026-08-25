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


def get_encode_lock(request: Request) -> threading.Lock:
    """Held around every call into BGE-M3.

    FlagEmbedding does not declare itself thread-safe, and the worker encodes
    on its own thread while search handlers encode on the threadpool's.
    """
    return request.app.state.encode_lock


def get_reranker(request: Request):
    """Loaded on the first request that asks for it, then cached.

    Loading at boot costs ~2GB that most requests never use; loading per
    request costs ~20s every time. The lock stops two concurrent first
    requests from loading it twice.
    """
    state = request.app.state
    if state.reranker is None:
        with _reranker_lock:
            if state.reranker is None:
                from infrastructure.embeddings.bge_reranker import BgeReranker
                state.reranker = BgeReranker()
    return state.reranker
