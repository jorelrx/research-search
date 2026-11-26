"""Concepts for the forge: find one, read the positions on it, read the debate.

Read only and no Neo4j, so these answer while the graph is down. Positions
and debate are Postgres only (`ConceptReader`); search also encodes the query
with the embedding model and asks the label vectors (`SearchConcepts`), never
a generative model. A merged concept id redirects (308) to the
concept it was merged into.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from domain.annotation.concept_search import EmptyConceptQuery
from presentation.api.deps import get_container
from presentation.api.schemas.concepts import (
    ConceptSearchOut, DebateOut, PositionsOut,
)

router = APIRouter(tags=["concepts"])


def _reader(request: Request):
    return get_container(request).concepts


def _resolve(request: Request, concept_id: int, view: str):
    """The concept's id, or a redirect to its survivor, or 404."""
    canonical = _reader(request).canonical(concept_id)
    if canonical is None:
        raise HTTPException(status_code=404, detail=f"concept {concept_id} not found")
    if canonical != concept_id:
        query = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(f"/concepts/{canonical}/{view}{query}",
                                status_code=308)
    return canonical


@router.get("/concepts/search", response_model=ConceptSearchOut)
def search(request: Request, q: str = Query(..., min_length=1),
           limit: int = Query(20, ge=1, le=200)) -> ConceptSearchOut:
    """By label (English or Portuguese, or a label merged into the concept),
    alias, or the nearest label vectors: accents, case and punctuation do not
    matter. `match` says which layer found each concept and `score` how well;
    `warnings` names a layer that failed (the answer then comes from the
    others)."""
    try:
        concepts, warnings = get_container(request).search_concepts(q, limit)
    except EmptyConceptQuery:
        raise HTTPException(status_code=422,
                            detail="q has no letter or digit to search for") from None
    return ConceptSearchOut(concepts=concepts, warnings=warnings)


@router.get("/concepts/{concept_id}/positions", response_model=PositionsOut)
def positions(request: Request, concept_id: int,
              limit: int = Query(100, ge=1, le=2000)):
    resolved = _resolve(request, concept_id, "positions")
    if isinstance(resolved, RedirectResponse):
        return resolved
    reader = _reader(request)
    return PositionsOut(concept=reader.concept(resolved),
                        positions=reader.positions(resolved, limit))


@router.get("/concepts/{concept_id}/debate", response_model=DebateOut)
def debate(request: Request, concept_id: int,
           limit: int = Query(50, ge=1, le=500)):
    resolved = _resolve(request, concept_id, "debate")
    if isinstance(resolved, RedirectResponse):
        return resolved
    reader = _reader(request)
    return DebateOut(concept=reader.concept(resolved),
                     relations=reader.debate(resolved, limit))
