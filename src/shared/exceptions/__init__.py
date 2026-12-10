"""Exceptions shared across layers."""
from __future__ import annotations


class AcervoError(Exception):
    """Base for every error this system raises on purpose."""


class InsufficientCoverage(AcervoError):
    """The parser lost too much content — the book does not enter the acervo."""


class SourceNotFound(AcervoError):
    """No book matched the given id or search term."""


class ZeroDenseVector(AcervoError):
    """The embedder produced a dense vector of zero norm.

    Downstream, a zeroed vector is not an error: cosine against it is a low
    score, the point count stays right, and `GET /books` reports the book as
    completed. That is how the whole index died twice in silence — 9.8% of the
    points on 2026-08-03, 100% of them on 2026-08-24. See
    `docs/medicoes/2026-08-03-incidente-vetores-zerados.txt`.
    """


class JobCancelled(AcervoError):
    """A running job was asked to stop.

    Raised from inside `ProgressReporter.advance`, the one call every long loop
    already makes. That is why cancellation needed no cancel token threaded
    through the use cases: every stage of `IngestBook` closes under
    `except BaseException` and re-raises, so this propagates cleanly and leaves
    no stage half-open.

    `partial`, when a stage of the growth cycle sets it on the way up, is
    that stage's result so far (as on `AnnotatorUnavailable`).
    """

    partial: dict | None = None


class AnnotatorUnavailable(AcervoError):
    """The annotation provider cannot be used right now.

    No session, quota exhausted, or failing several batches in a row. The book
    stays searchable; annotation stays pending and resumes from what was saved.

    `partial`, when set, is the result a loop had produced before it stopped
    (what is already stored), so a caller that catches this around the loop
    can still report what was done. `None`: nothing to report.
    """

    def __init__(self, *args: object, partial: dict | None = None) -> None:
        super().__init__(*args)
        self.partial = partial


class QuotaExhausted(AnnotatorUnavailable):
    """The provider's subscription quota is spent: the one stop that is
    nothing but waiting. A job that ends on it finishes `quota_exhausted`, not
    `failed`, and resumes later from what was saved.

    Raised only where a provider's usage-limit error is converted; an expired
    login, a bad provider setting and the "N in a row" stops stay a plain
    `AnnotatorUnavailable`. `role` names who was calling (`annotate`, `judge`,
    `librarian`, ...), and `resets_at` the moment the provider said the quota
    comes back, when it said one (ISO-8601, else empty).
    """

    def __init__(self, *args: object, partial: dict | None = None, role: str = "",
                 resets_at: str = "") -> None:
        super().__init__(*args, partial=partial)
        self.role = role
        self.resets_at = resets_at
