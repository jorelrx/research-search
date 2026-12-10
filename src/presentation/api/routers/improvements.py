"""The improvement proposals the growth loop writes, and a person's verdict on them.

Reading and deciding never call a model: the drafts are written by the cycle.
"""
from __future__ import annotations

import dataclasses

from fastapi import APIRouter, HTTPException, Path, Query, Request

from domain.growth.improvements import (IMPROVEMENT_STATUSES, Improvement, mirror_name,
                                        validate_decision)
from infrastructure.config.settings import settings
from presentation.api.deps import get_container
from presentation.api.schemas.improvements import (ImprovementDecisionIn, ImprovementListOut,
                                                   ImprovementOut)

router = APIRouter(tags=["growth"])

_MAX_ID = 2**63 - 1                                  # improvement.id is BIGSERIAL
_ImprovementId = Path(ge=1, le=_MAX_ID)


def _out(imp: Improvement) -> ImprovementOut:
    return ImprovementOut(**dataclasses.asdict(imp),
                          file=mirror_name(imp, settings().acervo_version))


def _not_found(improvement_id: int) -> HTTPException:
    return HTTPException(status_code=404, detail=f"improvement {improvement_id} not found")


@router.get("/improvements", response_model=ImprovementListOut)
def improvements(request: Request, status: str | None = None,
                 limit: int = Query(50, ge=1, le=500)) -> ImprovementListOut:
    if status is not None and status not in IMPROVEMENT_STATUSES:
        raise HTTPException(status_code=422, detail=validate_decision(status, None))
    rows = get_container(request).improvements.list(status, limit)
    return ImprovementListOut(improvements=[_out(r) for r in rows])


@router.get("/improvements/{improvement_id}", response_model=ImprovementOut)
def improvement(request: Request, improvement_id: int = _ImprovementId) -> ImprovementOut:
    found = get_container(request).improvements.get(improvement_id)
    if found is None:
        raise _not_found(improvement_id)
    return _out(found)


@router.patch("/improvements/{improvement_id}", response_model=ImprovementOut)
def decide(request: Request, body: ImprovementDecisionIn,
           improvement_id: int = _ImprovementId) -> ImprovementOut:
    errors = validate_decision(body.status, body.note)
    if errors:
        raise HTTPException(status_code=422, detail=errors)
    row = get_container(request).propose_improvements.decide(
        improvement_id, body.status, body.note)
    if row is None:
        raise _not_found(improvement_id)
    return _out(row)
