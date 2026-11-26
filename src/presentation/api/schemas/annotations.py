"""What the annotation routes accept and return."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class AnnotateIn(BaseModel):
    force: bool = False
    """Annotate every eligible fragment again, even those already done under
    the current prompt version."""
    paths: list[str] | None = None
    """Only these fragments (still skipping those already done unless
    `force`). Nothing is pruned; paths naming no eligible fragment are
    ignored and reported in the result's `unknown_paths`."""


class ResolveConceptsIn(BaseModel):
    dry_run: bool = False
    """Decide every merge and link and count them without applying any. The
    judge's verdicts are kept, so the real run does not pay for them again;
    the label vectors are synced (a derived index)."""


class RunOut(BaseModel):
    id: int
    provider: str
    model: str
    prompt_version: str
    status: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    fragments_total: int = 0
    fragments_done: int = 0
    fragments_failed: int = 0
    concepts_kept: int = 0
    claims_kept: int = 0
    quotes_rejected: int = 0
    error: str | None = None


class FragmentCountsOut(BaseModel):
    ok: int = 0
    error: int = 0


class AnnotatedConceptOut(BaseModel):
    label_en: str
    label_pt: str | None = None
    fragments: int


class AnnotatedClaimOut(BaseModel):
    path: str
    text_pt: str
    stance: str
    speaker: str
    speaker_name: str | None = None
    quote: str
    concepts: list[str] = []


class AnnotationsOut(BaseModel):
    book_id: int
    runs: list[RunOut]
    fragments: FragmentCountsOut
    concepts: list[AnnotatedConceptOut]
    claims: list[AnnotatedClaimOut]
