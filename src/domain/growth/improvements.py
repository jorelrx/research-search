"""Improvement proposals: what the growth loop could not fix by itself.

A proposal is evidence built by code, plus an optional LLM draft of a diagnosis
and a suggestion (drafted elsewhere, and only kept when it names a real file).
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime

from domain.growth.books import Attempt

IMPROVEMENT_KINDS = ("parsing", "chunking", "retrieval", "annotation", "other")
IMPROVEMENT_STATUSES = ("open", "accepted", "dismissed", "done")
MAX_NOTE_CHARS = 2000
MAX_DRAFT_CHARS = 3000
MAX_EVIDENCE_QUESTIONS = 20
# A stuck gap's title carries at most this much of its label (P-f).
TITLE_LABEL_CHARS = 80
_SLUG_CHARS = 50

# The files a draft may point at, by the kind of change.
KIND_FILES: dict[str, tuple[str, ...]] = {
    "parsing": (
        "src/infrastructure/parsing/gutenberg_parser.py",
        "src/infrastructure/parsing/strategies.py",
        "src/infrastructure/parsing/html_utils.py",
        "src/domain/parsing/label_rules.py",
    ),
    "chunking": (
        "src/application/chunking/chunk_book.py",
        "src/application/chunking/slice_windows.py",
    ),
    "retrieval": (
        "src/application/retrieval/search_acervo.py",
        "src/domain/retrieval/rrf.py",
        "src/domain/retrieval/search_config.py",
        "src/infrastructure/persistence/postgres/repositories/lexical_strategy.py",
    ),
    "annotation": (
        "src/infrastructure/annotation/llm_annotator.py",
        "src/application/annotation/annotate_book.py",
    ),
    "other": (
        "src/application/growth/choose_book.py",
        "src/infrastructure/growth/llm_librarian.py",
    ),
}
ALL_FILES = tuple(sorted({f for files in KIND_FILES.values() for f in files}))


@dataclass(frozen=True)
class Improvement:
    kind: str
    title: str
    evidence: dict
    gap_id: int | None = None
    book_id: int | None = None
    diagnosis: str = ""
    suggestion: str = ""
    status: str = "open"
    note: str = ""
    drafted: bool = False
    prompt_version: str = ""
    provider: str = ""
    model: str = ""
    id: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


def gap_kind(diagnosis: str | None, attempts: list[dict]) -> str:
    """The kind of change a stuck gap points at: a misranked gap, or a missing
    one that a completed book did not close, is the search's problem."""
    if diagnosis == "misranked" or any(a.get("state") == "completed" for a in attempts):
        return "retrieval"
    return "other"


def from_stuck_gap(gap: dict) -> Improvement:
    """The proposal for a stuck gap; `gap` is what `GapRepository.get` returns."""
    attempts = gap.get("attempts") or []
    evidence = {
        "source": "stuck_gap",
        "gap": {key: gap.get(key) for key in
                ("id", "label", "origin", "diagnosis", "book_attempts", "tune_attempts")},
        "questions": [{key: q.get(key) for key in ("search_id", "question", "feedback", "judgement")}
                      for q in (gap.get("questions") or [])[:MAX_EVIDENCE_QUESTIONS]],
        "diagnosis": gap.get("evidence"),
        "attempts": [{key: a.get(key) for key in
                      ("id", "book_id", "state", "reason", "outcome", "served", "total", "error")}
                     for a in attempts],
    }
    # P-f: the label cut at TITLE_LABEL_CHARS; a gap without one is named by its id.
    label = (gap.get("label") or f"gap {gap['id']}")[:TITLE_LABEL_CHARS].rstrip()
    return Improvement(kind=gap_kind(gap.get("diagnosis"), attempts),
                       title=f"Lacuna {gap['id']} sem saída: {label}",
                       evidence=evidence, gap_id=gap["id"])


_COVERAGE = re.compile(r"^coverage ([\d.]+)% below ([\d.]+)%")


def coverage_of(error: str) -> tuple[float, float] | None:
    """(coverage, minimum) in percent, when an ingest refused a book for low coverage."""
    match = _COVERAGE.match(error)
    return (float(match.group(1)), float(match.group(2))) if match else None


def from_coverage_refusal(a: Attempt) -> Improvement | None:
    """A parsing proposal for a book the gate refused; `None` for any other failure.
    It names the book, not the gap: the book is what the parser fails on."""
    measured = coverage_of(a.error)
    if a.book_id is None or measured is None:
        return None
    coverage, minimum = measured
    title = next((c.title for c in a.shortlist if c.book_id == a.book_id), "")
    evidence = {"source": "coverage_refusal", "book_id": a.book_id, "coverage": coverage,
                "min_coverage": minimum, "gap_id": a.gap_id, "attempt_id": a.id,
                "reason": a.reason, "title": title, "questions": list(a.questions)[:5]}
    return Improvement(kind="parsing", book_id=a.book_id, evidence=evidence,
                       title=f"Livro {a.book_id} recusado: cobertura {coverage:g}% abaixo de {minimum:g}%")


def cites_a_file(suggestion: str) -> bool:
    return any(path in suggestion for path in ALL_FILES)


def slug(title: str) -> str:
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-z0-9]+", "-", ascii_title.casefold()).strip("-")
    return text[:_SLUG_CHARS].rstrip("-") or "melhoria"


def mirror_name(imp: Improvement, version: str) -> str:
    """The markdown file's name; the acervo version keeps two versions' mirrors apart."""
    return f"{imp.created_at.astimezone():%Y-%m-%d}-v{version}-{imp.id}-{slug(imp.title)}.md"


def render_markdown(imp: Improvement) -> str:
    drafted = (f"sim ({imp.prompt_version}, {imp.provider}/{imp.model})"
               if imp.drafted else "não")
    evidence = json.dumps(imp.evidence, ensure_ascii=False, indent=2, sort_keys=True)
    return (f"# {imp.title}\n\n"
            f"- id: {imp.id}\n- tipo: {imp.kind}\n- estado: {imp.status}\n"
            f"- lacuna: {imp.gap_id if imp.gap_id is not None else '—'}\n"
            f"- livro: {imp.book_id if imp.book_id is not None else '—'}\n"
            f"- criada: {imp.created_at.astimezone():%Y-%m-%d %H:%M}\n"
            f"- redigida: {drafted}\n\n"
            f"## Diagnóstico\n\n{imp.diagnosis or '(ainda não redigido)'}\n\n"
            f"## Sugestão\n\n{imp.suggestion or '(ainda não redigida)'}\n\n"
            f"## Nota\n\n{imp.note or '—'}\n\n"
            f"## Evidência\n\n```json\n{evidence}\n```\n")


def validate_decision(status: str | None, note: str | None) -> list[str]:
    """Errors in a decision on a proposal; at least one of the two must be sent."""
    if status is None and note is None:
        return ["nothing to change: send status or note"]
    errors: list[str] = []
    if status is not None and status not in IMPROVEMENT_STATUSES:
        errors.append(f"status must be one of {', '.join(IMPROVEMENT_STATUSES)}, got {status!r}")
    if note is not None and len(note) > MAX_NOTE_CHARS:
        errors.append(f"note must be at most {MAX_NOTE_CHARS} characters, got {len(note)}")
    return errors
