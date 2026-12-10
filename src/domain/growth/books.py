"""Candidate books, cited authors and the record of an attempt to bring one in."""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date

from domain.annotation.anchor import concept_key
from domain.thoughts.mind import author_name, same_thinker, unify_names

_SUMMARY_CHARS = 600


@dataclass(frozen=True)
class Candidate:
    book_id: int
    title: str
    # Catalogue form: "Kant, Immanuel".
    authors: tuple[str, ...]
    subjects: tuple[str, ...]
    languages: tuple[str, ...]
    summary: str
    download_count: int
    # How many search terms returned this book.
    terms: int = 0


def candidate_from_row(row: dict) -> Candidate | None:
    """A Gutendex row as a candidate; `None` without an HTML format, which is
    the only one the parser reads."""
    if not any(key.startswith("text/html") for key in row.get("formats") or {}):
        return None
    summaries = row.get("summaries") or [""]
    return Candidate(
        book_id=row["id"],
        title=row.get("title") or "",
        authors=tuple(a["name"] for a in row.get("authors") or []),
        subjects=tuple(row.get("subjects") or []),
        languages=tuple(row.get("languages") or []),
        summary=summaries[0][:_SUMMARY_CHARS],
        download_count=row.get("download_count") or 0,
    )


def rank_candidates(found: dict[str, list[dict]], exclude: set[int],
                    limit: int = 10) -> list[Candidate]:
    """Merge the rows each term returned; the more terms return a book, the
    higher it ranks, then by downloads."""
    merged: dict[int, Candidate] = {}
    counts: dict[int, int] = {}
    for rows in found.values():
        seen_here: set[int] = set()
        for row in rows:
            candidate = candidate_from_row(row)
            if candidate is None or candidate.book_id in exclude \
                    or candidate.book_id in seen_here:
                continue
            seen_here.add(candidate.book_id)
            merged.setdefault(candidate.book_id, candidate)
            counts[candidate.book_id] = counts.get(candidate.book_id, 0) + 1
    ranked = sorted(merged.values(),
                    key=lambda c: (-counts[c.book_id], -c.download_count, c.book_id))
    return [replace(c, terms=counts[c.book_id]) for c in ranked[:limit]]


def by_author(rows: list[dict], author: str) -> list[dict]:
    """The rows with an author who is the same thinker as `author`."""
    return [row for row in rows
            if any(same_thinker(author_name(a["name"]), author)
                   for a in row.get("authors") or [])]


def cited_authors(quoted, catalogue, skipped):
    """Authors the acervo quotes and does not hold, most quoted first."""
    aliases = unify_names(quoted, catalogue)
    totals: dict[str, int] = {}
    for name, n in quoted.items():
        canonical = aliases.get(name, name)
        totals[canonical] = totals.get(canonical, 0) + n
    held = {aliases.get(a, a) for a in catalogue}
    out = [(name, n) for name, n in totals.items()
           if name not in held
           and not any(same_thinker(name, a) for a in catalogue)
           and concept_key(name) not in skipped]
    return sorted(out, key=lambda item: (-item[1], item[0]))


@dataclass
class Attempt:
    gap_id: int | None
    book_id: int | None
    origin: str
    state: str = "pending"
    reason: str = ""
    shortlist: tuple[Candidate, ...] = ()
    questions: tuple[str, ...] = ()
    cycle_id: str = ""
    id: int | None = None
    ingest_job_id: str = ""
    followup_job_id: str = ""
    error: str = ""
    # The book was already `completed` in the acervo when the attempt was
    # launched: only then does an ingest that ends `skipped` mean the book came
    # in another way (D-j), and not this ingest finishing after a restart.
    preexisting: bool = False
    # Followups the cycle's step 0 queued again after this attempt's was lost.
    sweeps: int = 0
    # Times its gap check came back `deferred`.
    deferrals: int = 0


# What `IngestBook` raises when the book itself is the cause, as the worker
# stores it (`job.error = str(exc)`): `InsufficientCoverage` ("coverage 42.0%
# below 90%. ...") and the chunking `ValueError` ("book N has no indexable
# fragments"). Fetching never lands here: a book without a readable HTML
# raises "HTML unavailable", which is also what an outage raises.
_BOOK_CAUSED = (re.compile(r"^coverage \S+% below \S+%"),
                re.compile(r"has no indexable fragments"))


def failed_attempt_state(job_state: str | None, error: str) -> str:
    """How an attempt whose ingest did not complete ends.

    `failed` (permanent: the book joins `failed_books` and the next candidate
    may be tried) only when the ingest failed because of the book itself;
    `error` (transient: nothing excluded, the gap tries again next cycle) for
    everything else — network, Qdrant, Postgres, a hand cancellation, an
    ingest that never finished.
    """
    if job_state == "failed" and any(p.search(error or "") for p in _BOOK_CAUSED):
        return "failed"
    return "error"


# The reasons an attempt ends `error` without its ingest job failing: a hand
# cancellation, an ingest that never finished, a followup lost too often.
INGEST_CANCELLED = "ingest cancelled"
INGEST_UNFINISHED = "ingest did not finish"
INGEST_QUOTA = "ingest stopped by quota"
FOLLOWUP_LOST = "followup lost"

# An ingest that failed transiently on this many distinct days (any gaps):
# the book stops being offered (a source that never answers for it). One
# outage, however many attempts it ends, is one day.
MAX_TRANSIENT_ERRORS = 3


def ingest_failure(error: str) -> bool:
    """Whether an `error` attempt ended because its ingest job failed."""
    return error not in (INGEST_CANCELLED, INGEST_UNFINISHED, INGEST_QUOTA) \
        and not error.startswith(FOLLOWUP_LOST)


def failed_books_of(attempts: Iterable[tuple[int, str, str, date | None]]) -> set[int]:
    """The books excluded for every gap, from `(book_id, state, error,
    finished_day)` of the `failed` and `error` attempts: one `failed` (the
    book's fault), or an ingest failure on `MAX_TRANSIENT_ERRORS` distinct
    local days. Cancellations, unfinished ingests and lost followups never
    count."""
    failed: set[int] = set()
    days: dict[int, set[date]] = {}
    for book_id, state, error, day in attempts:
        if state == "failed":
            failed.add(book_id)
        elif state == "error" and day is not None and ingest_failure(error or ""):
            days.setdefault(book_id, set()).add(day)
    return failed | {b for b, d in days.items() if len(d) >= MAX_TRANSIENT_ERRORS}


# A gap check deferred this many times stops holding its gap: the attempt is
# checked as `DEFERRED_OUT` and the gap may get another book.
MAX_DEFERRALS = 3
DEFERRED_OUT = "deferred_out"


def deferred_out(deferrals: int) -> bool:
    return deferrals >= MAX_DEFERRALS
