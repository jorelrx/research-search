"""`GET /search` — question plus filters, ranked. Read-only except for the
unanswered-question log.

Two things happen here that do not happen in `SearchAcervo`:

1. the strategy set becomes a per-request choice rather than process-wide
   configuration, which is what `STRATEGIES` as an environment variable could
   never be;
2. a search where *every* strategy failed becomes a 503. `SearchAcervo` returns
   an empty list either way, and in a terminal that reads as "nothing found".
   To an agent it reads as "the acervo does not cover this", which is a lie
   when the truth is that Qdrant is down.
"""
from __future__ import annotations

import time
from dataclasses import replace

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response

from application.retrieval.search_acervo import SearchAcervo
from domain.retrieval.filters import Filters
from presentation.api.deps import get_container, get_reranker
from presentation.api.schemas.concepts import ClaimOut
from domain.growth.records import Feedback
from presentation.api.schemas.search import FeedbackIn, FeedbackOut, PassageOut, SearchOut
from presentation.strategies import KNOWN, build_strategies, parse_strategy_names
from shared.utils.text import truncate_words

router = APIRouter(tags=["search"])


def _search_for(request: Request, names: list[str] | None) -> SearchAcervo:
    """The wired SearchAcervo under the active search configuration, with the
    requested strategies swapped in.

    Resolved first, so the strategies the 503 rule counts are the ones that
    run, and `?strategy=` replaces only the list: the active weights, k and
    sparse floor still hold. Everything expensive is shared: the embedding
    model, the hydrator and the neighbourhood come from the container built
    once at startup. Building the strategy list is cheap — the adapters hold
    no state beyond a collection name.
    """
    resolved = get_container(request).search_acervo.resolve()
    if not names:
        return resolved
    # The container's factory when the search has one (adapters without their
    # own floor, the config's applying); else the configured adapters.
    factory = resolved.strategy_factory or build_strategies
    return replace_strategies(resolved, factory(names))


def replace_strategies(search: SearchAcervo, strategies) -> SearchAcervo:
    return replace(search, strategies=strategies)


@router.get("/search", response_model=SearchOut)
def search(
    request: Request,
    response: Response,
    q: str = Query(min_length=1, description="The question. Required."),
    strategy: str | None = Query(
        default=None,
        description=f"Comma-separated subset of {', '.join(KNOWN)}. "
                    "`lexical` reads Postgres only; `dense`/`sparse` read "
                    "Qdrant only. Defaults to the configured set."),
    book: list[int] = Query(default=[]),
    author: list[str] = Query(default=[]),
    language: str | None = None,
    role: str | None = None,
    voice: str | None = None,
    top: int | None = None,
    excerpt: int = Query(default=120, ge=0,
                         description="Words per passage. 0 returns the whole text."),
    rerank: bool = False,
    explain: bool = False,
    neighbours: bool = False,
    notes: bool = False,
    claims: bool = Query(default=False, description="Attach the claims anchored in "
                                                    "each passage (Postgres only)."),
) -> SearchOut:
    try:
        names = parse_strategy_names(strategy) if strategy else None
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    search_acervo = _search_for(request, names)
    if rerank:
        search_acervo = replace_reranker(search_acervo, get_reranker(request))

    filters = Filters(books=list(book), authors=list(author), language=language,
                      role=role, voice=voice)

    started = time.perf_counter()
    passages, candidates, warnings = search_acervo(q, filters, top=top)
    took_ms = int((time.perf_counter() - started) * 1000)

    # Every strategy warned and nothing came back: this is a broken acervo, not
    # an unanswered question, so it must not be logged as one either.
    # `getattr` rather than `get_container` directly: a test that fakes
    # `_search_for` and never runs the lifespan has no container to log to,
    # and the search must still answer without one.
    container = getattr(request.app.state, "container", None)
    params = {"strategy": names, "book": list(book), "author": list(author),
              "language": language, "role": role, "voice": voice,
              "top": top, "rerank": rerank}
    config_version = getattr(search_acervo, "config_version", None)

    if not passages and len(warnings) >= len(search_acervo.strategies) and warnings:
        response.status_code = 503
        search_id = _record(container, q, params, passages, took_ms, 503, config_version)
        return SearchOut(question=q, took_ms=took_ms, candidates=candidates,
                         warnings=warnings, passages=[], search_id=search_id)

    if not passages and container is not None:
        container.log_unanswered(q)
    search_id = _record(container, q, params, passages, took_ms, 200, config_version)

    out = [_to_out(passage, excerpt, explain, neighbours, notes) for passage in passages]
    if claims and out:
        warnings = list(warnings) + _attach_claims(request, out)
    return SearchOut(question=q, took_ms=took_ms, candidates=candidates,
                     warnings=warnings, passages=out, search_id=search_id)


def _record(container, q, params, passages, took_ms, status,
            config_version: int | None = None) -> int | None:
    """Log the search; never raises, so a broken log cannot break `/search`."""
    if container is None:
        return None
    try:
        return container.record_search(q, params, passages, took_ms, status,
                                       config_version=config_version)
    except Exception:                                             # noqa: BLE001
        return None


@router.post("/search/{search_id}/feedback", response_model=FeedbackOut)
def search_feedback(body: FeedbackIn, request: Request,
                    # A BIGSERIAL: outside it Postgres would answer 500, not 404.
                    search_id: int = Path(ge=1, le=2**63 - 1)) -> FeedbackOut:
    """Tell the acervo whether a logged search served its question."""
    log = get_container(request).search_log
    if log.get(search_id) is None:
        raise HTTPException(status_code=404, detail="search not found")
    log.add_feedback(Feedback(search_id, body.verdict, body.reason,
                             tuple((p.book_id, p.path) for p in body.passages)))
    return FeedbackOut(search_id=search_id, verdict=body.verdict)


def _attach_claims(request: Request, passages: list[PassageOut]) -> list[str]:
    """One read for every passage; a failure leaves `claims` null on all of
    them and becomes a warning — the search itself still stands."""
    keys = [(p.book_id, p.path) for p in passages]
    try:
        found = get_container(request).concepts.claims_for(keys)
    except Exception as exc:                                      # noqa: BLE001
        text = str(exc).strip() or type(exc).__name__
        return [f"claims: {text.splitlines()[0]}"]
    for passage, key in zip(passages, keys):
        passage.claims = [ClaimOut.model_validate(c) for c in found.get(key, [])]
    return []


def replace_reranker(search: SearchAcervo, reranker) -> SearchAcervo:
    return replace(search, reranker=reranker)


def _to_out(passage, excerpt: int, explain: bool, neighbours: bool,
            notes: bool = False) -> PassageOut:
    fragment = passage.fragment
    return PassageOut(
        path=fragment.path,
        book_id=fragment.book_id,
        book_title=passage.book_title,
        authors=list(passage.author_names),
        breadcrumb=fragment.breadcrumb,
        text=fragment.text if excerpt == 0 else truncate_words(fragment.text, excerpt),
        voice=fragment.voice,
        role=fragment.role,
        language=fragment.language,
        url=passage.url,
        score=passage.score,
        rerank_score=getattr(passage, "rerank_score", None),
        strategies=passage.scores_by_strategy if explain else None,
        neighbours=[n.text for n in getattr(passage, "neighbours", [])]
                   if neighbours else None,
        notes=passage.notes if notes else None,
    )
