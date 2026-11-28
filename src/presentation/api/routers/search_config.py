"""The versioned search configurations: list, add, activate, tune.

Activating (or adding with `activate`) drops this process's cached active
configuration, so its next search runs under the new one at once; other
processes pick it up within the cache TTL. `POST /search/config/tune` queues
a `tune_search` job (the cycle's tune, on demand, with its own LLM budget).
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Path, Query, Request

from domain.jobs.job import JobKind
from domain.retrieval.search_config import SearchConfig, SearchParams
from presentation.api.deps import get_container, get_jobs
from presentation.api.schemas.jobs import JobAccepted
from presentation.api.schemas.search_config import (
    SearchConfigIn, SearchConfigListOut, SearchConfigOut, SearchParamsOut,
)

router = APIRouter(tags=["search"])


def _out(config: SearchConfig) -> SearchConfigOut:
    return SearchConfigOut(
        version=config.version, origin=config.origin, active=config.active,
        created_at=config.created_at, activated_at=config.activated_at,
        params=SearchParamsOut(**config.params.to_dict()), measures=config.measures)


@router.get("/search/config", response_model=SearchConfigListOut)
def list_configs(request: Request,
                 limit: int = Query(default=50, ge=1, le=500)) -> SearchConfigListOut:
    store = get_container(request).search_configs
    active = store.active()
    return SearchConfigListOut(active=_out(active) if active else None,
                               configs=[_out(c) for c in store.list(limit)])


@router.post("/search/config", response_model=SearchConfigOut, status_code=201)
def add_config(body: SearchConfigIn, request: Request) -> SearchConfigOut:
    container = get_container(request)
    base = container.search_configs.active()
    base_params = base.params if base else container.active_search_config.current()[0]
    given = body.model_dump(exclude_none=True, exclude={"activate"})
    weights = {**base_params.weight_map(), **(given.get("weights") or {})}
    params = SearchParams.of(
        given.get("strategies", base_params.strategies), weights,
        given.get("rrf_k", base_params.rrf_k),
        given.get("sparse_min_top_score", base_params.sparse_min_top_score),
        given.get("rerank_candidates", base_params.rerank_candidates))
    errors = params.validate()
    if errors:
        # Every error, nothing written.
        raise HTTPException(status_code=422, detail=errors)
    config = container.search_configs.add(params, "user", body.activate, {})
    if body.activate:
        container.active_search_config.invalidate()
    return _out(config)


@router.post("/search/config/{version}/activate", response_model=SearchConfigOut)
def activate_config(request: Request, version: int = Path(ge=1, le=2**31 - 1)) -> SearchConfigOut:
    container = get_container(request)
    config = container.search_configs.activate(version)
    if config is None:
        raise HTTPException(status_code=404, detail=f"search config {version} not found")
    container.active_search_config.invalidate()
    return _out(config)


@router.post("/search/config/tune", response_model=JobAccepted, status_code=202)
def tune(request: Request) -> JobAccepted:
    job_id = get_jobs(request).enqueue(JobKind.TUNE_SEARCH, None, {"manual": True})
    return JobAccepted(job_id=job_id, state="queued", events=f"/jobs/{job_id}/events")
