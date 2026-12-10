"""The growth loop: its settings, a manual cycle, the gaps it found.

The cycle is a job (it calls the judge); reading settings and gaps never
calls a model.
"""
from __future__ import annotations

import dataclasses
import logging

from fastapi import APIRouter, HTTPException, Path, Query, Request

from domain.growth.analysis import summarise
from domain.growth.diary import GrowthEvent
from domain.growth.records import GAP_STATES
from domain.jobs.job import JobKind
from infrastructure.llm.factory import PROVIDERS
from presentation.api.deps import get_container, get_jobs
from presentation.api.schemas.growth import (
    AnalysisLastRunOut, AnalysisOverviewOut, GapAnalysisListOut, GapAnalysisOut,
    GapDetailOut, GapListOut, GrowthRequestIn, GrowthRequestOut, GrowthRunDetailOut,
    GrowthRunListOut, GrowthSettingsIn, GrowthSettingsOut,
)
from presentation.api.schemas.jobs import JobAccepted

log = logging.getLogger(__name__)

router = APIRouter(tags=["growth"])

# `gap.id` is a BIGINT: beyond it Postgres raises, so the route answers 422.
GapId = Path(ge=1, le=2**63 - 1)


def _gap_events(container, gap_id: int) -> list[dict]:
    """The gap's diary; a read that fails is a warning and no events, so a
    reopen already committed never answers 500 because of it."""
    try:
        return container.growth_runs.gap_events(gap_id)
    except Exception as exc:                                      # noqa: BLE001
        log.warning("gap %s: diary not read: %s", gap_id, exc)
        return []


def _analysis_out(a: dict) -> GapAnalysisOut:
    """One stored analysis; its flat rows grouped into question x path."""
    questions: dict[str, dict] = {}
    for r in a["rows"]:
        q = questions.setdefault(r["question_norm"], {
            "question": r["question"], "question_norm": r["question_norm"], "paths": {}})
        unknown = bool(r.get("unknown")) or r["rank"] == "unknown"
        q["paths"][r["path"]] = {
            "rank": None if unknown else r["rank"], "unknown": unknown,
            "unavailable": bool(r.get("unavailable")), "deep_rank": r.get("deep_rank"),
            "empty": bool(r.get("empty")), "took_ms": r.get("took_ms") or 0,
            "top": r.get("top") or [], "causes": r.get("causes") or []}
    return GapAnalysisOut(
        id=a["id"], job_id=a["job_id"], stage=a["stage"], created_at=a["created_at"],
        config_version=a.get("config_version"), books=a.get("books") or [],
        summary=a.get("summary") or {}, questions=list(questions.values()))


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
def gap(request: Request, gap_id: int = GapId) -> GapDetailOut:
    container = get_container(request)
    found = container.gaps.get(gap_id)
    if found is None:
        raise HTTPException(status_code=404, detail=f"gap {gap_id} not found")
    return GapDetailOut(**found, events=_gap_events(container, gap_id))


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
def reopen_gap(request: Request, gap_id: int = GapId) -> GapDetailOut:
    container = get_container(request)
    gaps = container.gaps
    found = gaps.get(gap_id)
    if found is None:
        raise HTTPException(status_code=404, detail=f"gap {gap_id} not found")
    if not gaps.reopen(gap_id):
        raise HTTPException(
            status_code=409,
            detail=f"gap {gap_id} is {found['state']}, only stuck or closed gaps reopen")
    # Outside any cycle, so the diary keys it by the empty job id.
    container.growth_diary.write(
        "", [GrowthEvent("gap_reopened", gap_id=gap_id, data={"by": "api"})])
    return GapDetailOut(**gaps.get(gap_id), events=_gap_events(container, gap_id))


@router.get("/growth/runs", response_model=GrowthRunListOut)
def runs(request: Request, limit: int = Query(20, ge=1, le=200)) -> GrowthRunListOut:
    return GrowthRunListOut(runs=get_container(request).growth_runs.list(limit))


@router.get("/growth/runs/{job_id}", response_model=GrowthRunDetailOut)
def run_detail(request: Request, job_id: str) -> GrowthRunDetailOut:
    found = get_container(request).growth_runs.get(job_id)
    if found is None:
        raise HTTPException(status_code=404, detail=f"growth run {job_id!r} not found")
    return GrowthRunDetailOut(**found)


@router.get("/growth/gaps/{gap_id}/analysis", response_model=GapAnalysisListOut)
def gap_analysis(request: Request, gap_id: int = GapId,
                 limit: int = Query(20, ge=1, le=200)) -> GapAnalysisListOut:
    """The gap's analyses: the newest of each stage, then the history. The
    analyses outlive the gap, so 404 needs both to be missing."""
    container = get_container(request)
    history = container.gap_analyses.for_gap(gap_id, limit)
    if not history and container.gaps.get(gap_id) is None:
        raise HTTPException(status_code=404, detail=f"gap {gap_id} not found")
    latest = container.gap_analyses.latest([gap_id])
    return GapAnalysisListOut(
        gap_id=gap_id, latest={a["stage"]: _analysis_out(a) for a in latest},
        history=[_analysis_out(a) for a in history])


@router.get("/growth/analysis", response_model=AnalysisOverviewOut)
def analysis(request: Request) -> AnalysisOverviewOut:
    """The last run's summary and the running total, over the gaps that are
    not closed now; the closed ones with analyses are listed apart."""
    container = get_container(request)
    analyses = container.gap_analyses.latest()
    closed = {gap_id for gap_id in {a["gap_id"] for a in analyses}
              if (container.gaps.get(gap_id) or {}).get("state") == "closed"}
    last_run = None
    jobs = get_jobs(request).list_jobs(1, kind=JobKind.GAP_ANALYSIS)
    if jobs:
        result = jobs[0].result or {}
        last_run = AnalysisLastRunOut(
            job_id=jobs[0].id, state=str(jobs[0].state),
            summary=result.get("run_summary"))
    return AnalysisOverviewOut(
        last_run=last_run,
        summary=summarise([a for a in analyses if a["gap_id"] not in closed]),
        closed_gap_ids=sorted(closed))


@router.post("/growth/analysis/run", response_model=JobAccepted, status_code=202)
def run_analysis(request: Request) -> JobAccepted:
    """The gap analysis now. One already waiting is the answer: no duplicate."""
    jobs = get_jobs(request)
    queued = jobs.list_jobs(1, state="queued", kind=JobKind.GAP_ANALYSIS)
    job_id = queued[0].id if queued else jobs.enqueue(
        JobKind.GAP_ANALYSIS, None, {"cycle_id": ""})
    return JobAccepted(job_id=job_id, state="queued", events=f"/jobs/{job_id}/events")
