"""The growth loop: its settings, a manual cycle, the gaps it found.

The cycle is a job (it calls the judge); reading settings and gaps never
calls a model.
"""
from __future__ import annotations

import dataclasses

from fastapi import APIRouter, HTTPException, Query, Request

from domain.growth.records import GAP_STATES
from domain.jobs.job import JobKind
from infrastructure.llm.factory import PROVIDERS
from presentation.api.deps import get_container, get_jobs
from presentation.api.schemas.growth import (
    GapDetailOut, GapListOut, GrowthRequestIn, GrowthRequestOut, GrowthSettingsIn,
    GrowthSettingsOut,
)
from presentation.api.schemas.jobs import JobAccepted

router = APIRouter(tags=["growth"])


def _out(gs) -> GrowthSettingsOut:
    return GrowthSettingsOut(**dataclasses.asdict(gs))


@router.get("/growth/settings", response_model=GrowthSettingsOut)
def get_settings(request: Request) -> GrowthSettingsOut:
    return _out(get_container(request).growth_settings.get())


@router.patch("/growth/settings", response_model=GrowthSettingsOut)
def patch_settings(request: Request, body: GrowthSettingsIn) -> GrowthSettingsOut:
    """Merged with the current row and validated as a whole before anything
    is written: 422 with every error, and nothing changed."""
    store = get_container(request).growth_settings
    changed = body.model_dump(exclude_none=True)
    merged = dataclasses.replace(store.get(), **changed)
    errors = merged.validate(PROVIDERS)
    if errors:
        raise HTTPException(status_code=422, detail=errors)
    return _out(store.update(**changed))


@router.post("/growth/run", response_model=JobAccepted, status_code=202)
def run(request: Request) -> JobAccepted:
    """A cycle now, whatever the clock says. It claims no day: the clock's
    cycle of today still runs (or already ran) on its own."""
    job_id = get_jobs(request).enqueue(JobKind.GROWTH_CYCLE, None, {"manual": True})
    return JobAccepted(job_id=job_id, state="queued", events=f"/jobs/{job_id}/events")


@router.get("/growth/gaps", response_model=GapListOut)
def gaps(request: Request, state: str | None = None,
         limit: int = Query(50, ge=1, le=500)) -> GapListOut:
    if state is not None and state not in GAP_STATES:
        raise HTTPException(
            status_code=422,
            detail=f"state must be one of {', '.join(GAP_STATES)}, got {state!r}")
    return GapListOut(gaps=get_container(request).gaps.list(state, limit))


@router.get("/growth/gaps/{gap_id}", response_model=GapDetailOut)
def gap(request: Request, gap_id: int) -> GapDetailOut:
    found = get_container(request).gaps.get(gap_id)
    if found is None:
        raise HTTPException(status_code=404, detail=f"gap {gap_id} not found")
    return GapDetailOut(**found)


@router.post("/growth/requests", response_model=GrowthRequestOut, status_code=201)
def request_book(request: Request, body: GrowthRequestIn) -> GrowthRequestOut:
    """A user's wish for a book: it becomes a gap already diagnosed as missing,
    so the next cycle goes straight to the book queue."""
    if not any(c.isalnum() for c in body.description):
        raise HTTPException(status_code=422,
                            detail="description needs at least a letter or a digit")
    try:
        gap_id = get_container(request).request_book(body.description)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    job_id = None
    if body.run_now:
        job_id = get_jobs(request).enqueue(
            JobKind.GROWTH_CYCLE, None, {"manual": True, "request": gap_id})
    return GrowthRequestOut(gap_id=gap_id, job_id=job_id)


@router.post("/growth/gaps/{gap_id}/reopen", response_model=GapDetailOut)
def reopen_gap(request: Request, gap_id: int) -> GapDetailOut:
    gaps = get_container(request).gaps
    found = gaps.get(gap_id)
    if found is None:
        raise HTTPException(status_code=404, detail=f"gap {gap_id} not found")
    if not gaps.reopen(gap_id):
        raise HTTPException(
            status_code=409,
            detail=f"gap {gap_id} is {found['state']}, only stuck or closed gaps reopen")
    return GapDetailOut(**gaps.get(gap_id))
