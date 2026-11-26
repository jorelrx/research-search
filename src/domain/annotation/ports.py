from __future__ import annotations

from typing import Protocol

from domain.annotation.drafts import (
    AnnotationInput, ClaimDraft, ConceptDraft, FragmentDraft,
)
from domain.annotation.concept_search import ConceptHit
from domain.annotation.resolution import ConceptLabel, ConceptPair, ConceptVerdict


class Annotator(Protocol):
    provider: str
    model: str
    prompt_version: str

    def annotate(self, inputs: list[AnnotationInput]) -> list[FragmentDraft]: ...


class AnnotationStore(Protocol):
    def done(self, book_id: int, prompt_version: str) -> dict[str, str]:
        """path -> text_sha of the fragments already annotated `ok`."""
        ...

    def start_run(self, book_id: int, provider: str, model: str,
                  prompt_version: str, total: int) -> int:
        """Opens a run; an earlier run of the book still `running` is closed as
        `failed` (with one worker per version it belongs to a dead process)."""
        ...

    def save_fragment(self, run_id: int, book_id: int, path: str, sha: str,
                      concepts: list[ConceptDraft],
                      claims: list[ClaimDraft]) -> None: ...

    def mark_failed(self, run_id: int, book_id: int, path: str, sha: str,
                    error: str) -> None: ...

    def prune(self, book_id: int, keep: dict[str, str]) -> int: ...

    def update_run(self, run_id: int, counters: dict) -> None:
        """Persists the counters so far (`fragments_done`, `fragments_failed`,
        `concepts_kept`, `claims_kept`, `quotes_rejected`), once per batch."""
        ...

    def finish_run(self, run_id: int, status: str, counters: dict,
                   error: str | None = None) -> None: ...


class ConceptJudge(Protocol):
    """Decides, by LLM, what two close labels are to each other."""
    provider: str
    model: str
    prompt_version: str

    def judge(self, pairs: list[ConceptPair]) -> list[ConceptVerdict]: ...


class ConceptNeighbours(Protocol):
    """A vector index over concept labels."""

    def sync(self, labels: list[ConceptLabel]) -> int:
        """Encodes the labels with no point or a changed text, drops the points
        of concepts that no longer exist. Returns how many it encoded."""
        ...

    def neighbours(self, concept_id: int, k: int,
                   min_score: float) -> list[tuple[int, float]]:
        """Up to `k` other concepts scoring at least `min_score`, best first."""
        ...

    def similarity(self, pairs: list[tuple[int, int]]) -> dict[tuple[int, int], float]:
        """Cosine of the two label points of each pair; 0.0 when a point is
        missing."""
        ...


class ConceptStore(Protocol):
    """Where concept merges and links are recorded (Postgres)."""

    def labels(self) -> list[ConceptLabel]: ...

    def merge(self, from_id: int, into_id: int, method: str, score: float,
              prompt_version: str = "") -> None:
        """Moves everything of `from_id` onto `into_id` and deletes it.
        Its key is kept in `concept_merge`, so a later annotation carrying
        that label lands on `into_id`; earlier merges into `from_id` are
        repointed, so chains never break."""
        ...

    def link(self, a_id: int, b_id: int, kind: str) -> None:
        """`broader`: a is the more general concept. Idempotent."""
        ...

    def judged(self, prompt_version: str) -> dict[tuple[str, str], str]:
        """Verdicts already given under this prompt, by sorted key pair; the
        verdict reads from the first key to the second."""
        ...

    def record_verdict(self, a_key: str, b_key: str, verdict: str,
                       prompt_version: str) -> None: ...


class ConceptLexicon(Protocol):
    """The literal side of `/concepts/search` (Postgres)."""

    def lexical(self, key: str, limit: int) -> list[ConceptHit]:
        """`key` is `concept_key` of the query. Equal to a concept's key, its
        `label_pt_key` or a key merged into it is a `label` hit; equal to an
        alias, an `alias` hit; prefixes of the same score lower. Best hit per
        concept, at most `limit`."""
        ...

    def canonical_many(self, ids: list[int]) -> dict[int, int]:
        """Live id -> itself; id merged away (`concept_merge.from_id`) -> its
        survivor; anything else is absent."""
        ...

    def concepts(self, ids: list[int]) -> dict[int, dict]:
        """The `ConceptOut` fields of each live id."""
        ...


class ConceptVectorIndex(Protocol):
    """Nearest concept labels to a query vector (Qdrant)."""

    def nearest(self, vector: list[float], limit: int, min_score: float,
                offset: int = 0) -> list[tuple[int, float]]:
        """(point id, cosine) best first, from `offset`; ids may name concepts
        that no longer exist."""
        ...
