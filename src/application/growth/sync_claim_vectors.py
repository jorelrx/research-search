"""Keeps the claim index in step with the `claim` table (spec 6.3, B2).

One dense point per claim, encoded from `claim.text_pt`, keyed by the claim
id. A sync encodes only the claims without a point and deletes the points of
claims that no longer exist (a re-annotation deletes and re-inserts claims, so
their ids change). Nothing writes to the index on the annotation path: this
runs as a step of a job, inside a stage its caller opened — it only reports
its own count (`set_total`/`advance`) and never opens one.

Each batch is written before `advance`, so a cancel (`JobCancelled`, raised
from `advance`) keeps what was written and the next sync resumes from it.
"""
from __future__ import annotations

from domain.embeddings.ports import EmbeddingModel
from domain.retrieval.ports import ClaimIndex, ClaimSource
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import ZeroDenseVector


class SyncClaimVectors:
    def __init__(self, claims: ClaimSource, index: ClaimIndex, embedder: EmbeddingModel,
                 progress: ProgressReporter = NullProgress(), batch: int = 64) -> None:
        self.claims = claims
        self.index = index
        self.embedder = embedder
        self.progress = progress
        self.batch = batch

    def __call__(self) -> dict:
        self.index.ensure()
        stored = self.index.ids()
        existing = self.claims.ids()
        gone = sorted(stored - existing)
        if gone:
            self.index.delete(gone)
        missing = sorted(existing - stored)
        self.progress.set_total(len(missing))
        added = 0
        # Only the missing claims' text is read, one batch at a time. A claim
        # deleted since `ids()` is simply absent from its batch.
        for start in range(0, len(missing), self.batch):
            rows = self.claims.claims_by_ids(missing[start:start + self.batch])
            if rows:
                added += self._write(rows)
        return {"added": added, "removed": len(gone), "total": len(existing)}

    def _write(self, rows: list[tuple[int, int, str, str]]) -> int:
        dense, _sparse = self.embedder.encode_documents([text for *_, text in rows])
        for (claim_id, _book, _path, text), vector in zip(rows, dense):
            if not any(vector):
                raise ZeroDenseVector(
                    f"claim {claim_id} ({text[:80]!r}): the embedder returned a dense "
                    "vector of zero norm. Refusing to write it.")
        self.index.upsert([(claim_id, book_id, path, list(vector))
                           for (claim_id, book_id, path, _text), vector
                           in zip(rows, dense)])
        self.progress.advance(len(rows))
        return len(rows)
