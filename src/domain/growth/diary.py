"""The growth diary: what each stage of a cycle did, read off its result.

Translators are tolerant on purpose: a missing key is no event (a skipped
stage, a fake's result), and a malformed entry is skipped, never raised, so a
diary can never fail the cycle that fed it.
"""
from __future__ import annotations

from dataclasses import dataclass, field

EVENT_KINDS = (
    "gap_opened", "gap_reopened", "gap_diagnosed", "book_chosen", "ingest_launched",
    "ingest_finished", "gap_closed", "gap_stuck", "tune_accepted", "tune_rejected",
    "concept_route", "improvement_written", "improvement_drafted", "budget_exhausted",
    "mind_phase", "gap_analysed",
)

_TUNE_FIELDS = ("version", "net_wins", "judged", "candidates", "covered_gaps", "tuned_gaps")
_MIND_PHASES = ("annotated", "related", "projected")


@dataclass(frozen=True)
class GrowthEvent:
    kind: str
    gap_id: int | None = None
    book_id: int | None = None
    data: dict = field(default_factory=dict)


def _gap_events(kind: str, ids, data: dict) -> list[GrowthEvent]:
    return [GrowthEvent(kind, gap_id=g, data=dict(data)) for g in ids or []]


def stage_events(key: str, result: dict) -> list[GrowthEvent]:
    """The diary of one cycle stage, read off its result."""
    out: list[GrowthEvent] = []
    if key == "gaps":
        out += _gap_events("gap_opened", result.get("opened"), {})
        out += _gap_events("gap_reopened", result.get("reopened"), {"by": "question"})
    elif key == "diagnose":
        out += [GrowthEvent("gap_diagnosed", gap_id=entry[0], data={"diagnosis": entry[1]})
                for entry in result.get("diagnoses") or [] if len(entry) == 2]
    elif key == "grow":
        out += _gap_events("gap_closed", result.get("closed"), {"by": "grow"})
    elif key == "tune":
        tune = result.get("tune") or {}
        if tune.get("measured"):
            kind = "tune_accepted" if tune.get("accepted") else "tune_rejected"
            out.append(GrowthEvent(kind, data={k: tune[k] for k in _TUNE_FIELDS if k in tune}))
        concepts = result.get("concepts") or {}
        out += _gap_events("concept_route", concepts.get("reached"),
                           {"resolve_job_id": concepts.get("resolve_job_id")})
        out += _gap_events("gap_closed", result.get("closed"), {"by": "tune"})
        out += _gap_events("gap_stuck", result.get("stuck"), {"by": "tune"})
    elif key == "close":
        out += _gap_events("gap_closed", result.get("closed"), {"by": "rerun"})
        proposals = result.get("improvements") or {}
        for name, kind in (("written", "improvement_written"), ("drafted", "improvement_drafted")):
            out += [GrowthEvent(kind, gap_id=i.get("gap_id"), book_id=i.get("book_id"),
                                data={"improvement_id": i["id"], "kind": i["kind"],
                                      "drafted": i["drafted"]})
                    for i in proposals.get(name) or [] if {"id", "kind", "drafted"} <= i.keys()]
    if result.get("budget_exhausted"):
        out.append(GrowthEvent("budget_exhausted", data={"stage": key}))
    return out


def followup_events(result: dict) -> list[GrowthEvent]:
    """The diary of a finished book followup; one still waiting writes nothing."""
    if "ingest" not in result:
        return []
    gap_id, book_id = result.get("gap_id"), result.get("book_id")
    out = [GrowthEvent("ingest_finished", gap_id=gap_id, book_id=book_id,
                       data={"attempt_id": result.get("attempt"), "state": result["ingest"],
                             "skipped": result.get("skipped", False)})]
    if (result.get("check") or {}).get("outcome") == "closed":
        out.append(GrowthEvent("gap_closed", gap_id=gap_id, book_id=book_id,
                               data={"by": "book", "attempt_id": result.get("attempt")}))
    if result.get("gap") == "stuck":
        out.append(GrowthEvent("gap_stuck", gap_id=gap_id, book_id=book_id, data={"by": "book"}))
    return out


def mind_events(result: dict) -> list[GrowthEvent]:
    """One event per book and phase the run moved: the lists name the books
    whose phase changed in that run, nothing else (`GrowMind`'s `moved`)."""
    return [GrowthEvent("mind_phase", book_id=book, data={"phase": phase})
            for phase in _MIND_PHASES for book in result.get(phase) or []]


def analysis_events(entries: list[dict]) -> list[GrowthEvent]:
    """One `gap_analysed` per analysis saved by the `gap_analysis` job:
    `{gap_id, stage, served_by}`; an entry without a gap id is skipped."""
    return [GrowthEvent("gap_analysed", gap_id=e["gap_id"],
                        data={"stage": e.get("stage"), "served_by": list(e.get("served_by") or [])})
            for e in entries if isinstance(e, dict) and e.get("gap_id") is not None]


def launch_events(attempt_id: int, book_id: int, gap_id: int | None, origin: str, reason: str,
                  title: str, ingest_job_id: str, followup_job_id: str) -> list[GrowthEvent]:
    """The diary of one book launched: chosen, then its ingest queued."""
    return [
        GrowthEvent("book_chosen", gap_id=gap_id, book_id=book_id,
                    data={"attempt_id": attempt_id, "origin": origin, "reason": reason,
                          "title": title}),
        GrowthEvent("ingest_launched", gap_id=gap_id, book_id=book_id,
                    data={"attempt_id": attempt_id, "ingest_job_id": ingest_job_id,
                          "followup_job_id": followup_job_id}),
    ]
