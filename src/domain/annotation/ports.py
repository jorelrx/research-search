from __future__ import annotations

from typing import Protocol

from domain.annotation.drafts import (
    AnnotationInput, ClaimDraft, ConceptDraft, FragmentDraft,
)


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
