"""The daily gap analysis (spec 6.4): which search paths serve a gap's questions.

Pure rules, no store and no model. A *path* is one way of searching a
question (a strategy alone, the active configuration, the active one with a
rerank or with a mind strategy added); each returns its top `TOP` keys
`(book_id, path)`. A path *serves* a question when a relevant passage is in
that top: its rank is an `int`. `None` means no relevant passage and every
passage judged; `"unknown"` means no relevant passage but some passage still
unjudged — never counted as an error, never as served.
"""
from __future__ import annotations

import hashlib
import json
import re
import statistics
from datetime import datetime, timedelta

from domain.growth.gaps import normalise_question

PATHS = ("dense", "lexical", "sparse", "active", "active+rerank12", "active+rerank40",
         "concept", "claim", "active+concept", "active+claim")
MIND_PATHS = ("concept", "claim", "active+concept", "active+claim")
STAGES = ("baseline", "after_ingest", "after_mind")
TOP = 8
JUDGE_PER_CALL = 24
JUDGE_CALLS = 2
MAX_AGE = timedelta(days=7)

# The verdicts that make a passage relevant (`client`: a client pointed at it).
RELEVANT = ("relevant", "client")
UNKNOWN = "unknown"

# The rule codes `causes` can return, in the order it returns them.
CAUSES = ("lexical_empty", "or_operator", "minus_operator", "dense_deep",
          "rerank_rescues", "mind_rescues", "nobody")

_OR = re.compile(r"(?i)\w\s+or\s+\w")
_MINUS = re.compile(r"(^|\s)-\w")

Key = tuple[int, str]


def analysis_stage(latest_phase: str | None) -> str:
    """The stage of an analysis from the mind phase of the gap's latest book
    (that of its most recent completed attempt); `None`: no such book.

    The cut is `related`, not `projected`: no path reads the graph, and with
    Neo4j down the books stop at `related`."""
    if latest_phase is None:
        return "baseline"
    if latest_phase in ("related", "projected"):
        return "after_mind"
    return "after_ingest"


def fingerprint(config_version: int | None, questions: list[str],
                books: list[tuple[int, str]], unavailable: tuple[str, ...] = ()) -> str:
    """The mark of what an analysis looked at: the active configuration, the
    distinct questions (normalised) and the books with their mind phase.

    `unavailable` names the paths that could not be measured (a mind strategy
    that failed). It enters the mark only when not empty, so a partial
    analysis never carries the mark the next run computes (always with every
    path): the gap is due again the next day instead of skipped for a week."""
    marked = {"config": config_version,
              "questions": sorted({normalise_question(q) for q in questions}),
              "books": sorted([int(b), str(p)] for b, p in books)}
    if unavailable:
        marked["unavailable"] = sorted(set(unavailable))
    canonical = json.dumps(marked, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def is_due(last: tuple[str, datetime] | None, current: str, now: datetime) -> bool:
    """A gap is analysed again when it never was, when its mark changed, or
    when the last analysis is `MAX_AGE` old (the mind grows in other books)."""
    if last is None:
        return True
    mark, at = last
    return mark != current or now - at >= MAX_AGE


def is_served(rank: object) -> bool:
    return isinstance(rank, int) and not isinstance(rank, bool)


def is_judged_miss(entry: dict | None) -> bool:
    """A path measured, every passage of its top judged, none relevant: rank
    `None`, not `"unknown"` and not unavailable. An absent path is no miss."""
    return (entry is not None and entry.get("rank") is None
            and not entry.get("unavailable"))


def first_relevant(top: list[Key], verdicts: dict[Key, str]) -> int | str | None:
    """1-based rank of the first relevant key; else `"unknown"` when a key has
    no verdict yet; else `None`."""
    for rank, key in enumerate(top, start=1):
        if verdicts.get(key) in RELEVANT:
            return rank
    if any(key not in verdicts for key in top):
        return UNKNOWN
    return None


def to_judge(paths: dict[str, list[Key]], verdicts: dict[Key, str],
             exclude: set[Key] | frozenset[Key] = frozenset()) -> list[list[Key]]:
    """The unjudged keys of every path's top `TOP`, best rank across paths
    first (ties in `PATHS` order), in chunks of `JUDGE_PER_CALL`, at most
    `JUDGE_CALLS` chunks; what is left stays unjudged. `exclude` (keys that
    cannot be judged, say no text to show) takes no slot; the ranks of the
    others are unchanged."""
    order = {name: i for i, name in enumerate(PATHS)}
    best: dict[Key, tuple[int, int]] = {}
    for name, top in paths.items():
        for rank, key in enumerate(top[:TOP], start=1):
            key = (key[0], key[1])
            if key in verdicts or key in exclude:
                continue
            place = (rank, order.get(name, len(PATHS)))
            if key not in best or place < best[key]:
                best[key] = place
    ranked = sorted(best, key=lambda k: best[k])
    chunks = [ranked[i:i + JUDGE_PER_CALL] for i in range(0, len(ranked), JUDGE_PER_CALL)]
    return chunks[:JUDGE_CALLS]


def causes(question: str, row: dict[str, dict]) -> list[str]:
    """Rule codes for why a question is (not) served, read off its paths
    (`row[path]` with `rank`, `empty`, and `deep_rank` for dense). No model.

    A rescue needs a proven miss: `rerank_rescues` only when `active` is a
    judged miss (`is_judged_miss`), `mind_rescues` only when every non-mind
    path present is one — an `unknown` or unavailable path might serve."""
    def rank(path: str):
        return (row.get(path) or {}).get("rank")

    served = {p for p in row if is_served(rank(p))}
    plain = [p for p in row if p not in MIND_PATHS]
    out = []
    if (row.get("lexical") or {}).get("empty"):
        out.append("lexical_empty")
    if _OR.search(question):
        out.append("or_operator")
    if _MINUS.search(question):
        out.append("minus_operator")
    deep = (row.get("dense") or {}).get("deep_rank")
    if is_served(deep) and deep > TOP:
        out.append("dense_deep")
    if is_judged_miss(row.get("active")) and (
            is_served(rank("active+rerank12")) or is_served(rank("active+rerank40"))):
        out.append("rerank_rescues")
    if (plain and all(is_judged_miss(row[p]) for p in plain)
            and served & set(MIND_PATHS)):
        out.append("mind_rescues")
    if not served and not any(rank(p) == UNKNOWN for p in row):
        out.append("nobody")
    return out


def served_by(rows: list[dict]) -> list[str]:
    """The paths (in `PATHS` order) that serve at least one question."""
    serving = {r["path"] for r in rows if is_served(r.get("rank"))}
    return [p for p in PATHS if p in serving] + sorted(serving - set(PATHS))


def _newest_per_gap(analyses: list[dict]) -> list[dict]:
    newest: dict[int, dict] = {}
    for a in analyses:
        held = newest.get(a["gap_id"])
        if held is None or a["id"] > held["id"]:
            newest[a["gap_id"]] = a
    return [newest[g] for g in sorted(newest)]


def _paths(analyses: list[dict]) -> dict[str, dict]:
    out = {}
    for path in PATHS:
        gaps = sum(1 for a in analyses if path in served_by(a["rows"]))
        ranks = [r["rank"] for a in analyses for r in a["rows"]
                 if r["path"] == path and is_served(r.get("rank"))]
        out[path] = {"served": gaps, "median_rank": statistics.median(ranks) if ranks else None}
    return out


def summarise(analyses: list[dict]) -> dict:
    """Per path, over the newest analysis of each gap: how many gaps it serves
    and its median rank; the same per stage (`by_stage`); the gaps the mind
    helped (newest `after_mind` analysis served by a mind path, every other
    path a judged miss — an `unknown` or unavailable one may serve); the gaps no path serves; and the causes, counted once per question.

    Each analysis: `id`, `gap_id`, `stage`, `rows` (`question_norm`, `path`,
    `rank`, `causes`)."""
    newest = _newest_per_gap(analyses)
    counts: dict[str, int] = {}
    for a in newest:
        seen: set[str] = set()
        for r in a["rows"]:
            if r.get("question_norm") in seen:
                continue
            seen.add(r.get("question_norm"))
            for code in r.get("causes") or []:
                counts[code] = counts.get(code, 0) + 1
    by_stage = {}
    for stage in STAGES:
        staged = _newest_per_gap([a for a in analyses if a["stage"] == stage])
        if staged:
            by_stage[stage] = {"gaps": len(staged), "paths": _paths(staged)}
    mind_helped = []
    for a in _newest_per_gap([a for a in analyses if a["stage"] == "after_mind"]):
        serving = set(served_by(a["rows"]))
        plain = [r for r in a["rows"] if r["path"] not in MIND_PATHS]
        if (serving & set(MIND_PATHS) and plain
                and all(is_judged_miss(r) for r in plain)):
            mind_helped.append(a["gap_id"])
    return {
        "gaps": len(newest),
        "paths": _paths(newest),
        "by_stage": by_stage,
        "mind_helped": mind_helped,
        "unserved": [a["gap_id"] for a in newest if not served_by(a["rows"])],
        "causes": counts,
    }
