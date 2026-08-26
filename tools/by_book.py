"""The evaluation, cut by book.

`tools/evaluate.py` answers "does adding a method cost a hit?" over the whole
gold set. That average hides two things by construction: which book search
serves badly, and which ingested books nothing is measuring at all. This module
answers both.

It reports counts alongside rates on purpose. Per book the sample is small —
around 15 questions, a standard error near 12pp — which is enough to separate a
broken book from a healthy one and not enough to separate 80% from 85%. Showing
`7/12 (58%)` says that; showing `58%` does not.
"""
from __future__ import annotations

from dataclasses import dataclass

import gold


@dataclass(frozen=True)
class Coverage:
    measured: list[int]   # ingested and covered by the gold set
    uncovered: list[int]  # ingested, no gold file — the work queue
    orphaned: list[int]   # gold file, not ingested — questions that cannot hit


def coverage(ingested: set[int], covered: set[int]) -> Coverage:
    return Coverage(
        measured=sorted(ingested & covered),
        uncovered=sorted(ingested - covered),
        orphaned=sorted(covered - ingested),
    )


@dataclass(frozen=True)
class Score:
    n: int
    top1: int
    top3: int
    recall: int
    mrr: float


def score(query_ids: list[str], ranks: dict[str, int | None]) -> Score:
    """One book's numbers, from the run's ranks restricted to its questions."""
    found = [ranks[qid] for qid in query_ids if ranks.get(qid)]
    total = len(query_ids)
    return Score(
        n=total,
        top1=sum(1 for rank in found if rank == 1),
        top3=sum(1 for rank in found if rank <= 3),
        recall=len(found),
        mrr=(sum(1 / rank for rank in found) / total) if total else 0.0,
    )


# A configuration that adds a stage on top of the same fan-out is not what a
# plain, unranked `GET /search` runs, so these keys disqualify an entry from
# being the production one even when its `strategies` match.
_EXTRA_STAGES = ("rerank", "weights", "sparse_floor", "rerank_floor")


def production_config(configs: list[dict],
                      strategies: str) -> tuple[dict, str | None]:
    """The enumerated configuration that matches what actually ships.

    Read from `settings().strategies` rather than a flag in `CONFIGS`, because
    a flag drifts: the one that used to live there marked `all` long after
    `dense,lexical` became the default.
    """
    wanted = {name.strip() for name in strategies.split(",") if name.strip()}
    for config in configs:
        if set(config["strategies"]) != wanted:
            continue
        if any(key in config for key in _EXTRA_STAGES):
            continue
        return config, None

    clean = [config for config in configs
             if not any(key in config for key in _EXTRA_STAGES)]
    widest = max(clean or configs, key=lambda c: len(c["strategies"]))
    return widest, (
        f"STRATEGIES is {strategies!r}, which the ablation does not enumerate; "
        f"the per-book sections below measure {widest['name']!r} instead")


def ingested_books() -> dict[int, str]:
    """Every book in the acervo, by id — including the ones nothing measures."""
    from infrastructure.persistence.postgres.connection import connect

    with connect() as connection, connection.cursor() as cursor:
        cursor.execute("select id, title from book order by id")
        return {book_id: title for book_id, title in cursor.fetchall()}


def _label(book_id: int, title: str, width: int = 22) -> str:
    text = f"{book_id} {title}"
    return text[:width]


def _rate(hits: int, total: int) -> str:
    return f"{hits:>2} ({hits / total:.0%})" if total else "—"


def render(books: dict[int, gold.Book],
           ingested: dict[int, str],
           results: dict[str, dict[str, int | None]],
           configs: list[dict],
           strategies: str,
           only: list[int] | None = None) -> str:
    """The three per-book sections, as one block of text."""
    config, warning = production_config(configs, strategies)
    ranks = results[config["name"]]
    sets = coverage(set(ingested), gold.covered(books))

    wanted = set(only) if only else None
    def keep(book_id: int) -> bool:
        return wanted is None or book_id in wanted

    # A book file with no questions has nothing to divide by; it reads as
    # uncovered, which is what it is.
    measured = [b for b in sets.measured if keep(b) and books[b].queries]
    uncovered = [b for b in sets.uncovered if keep(b)]
    lines: list[str] = []
    if warning:
        lines += [f"  ! {warning}", ""]

    # ---- section 1: one line per book
    lines += ["=" * 78,
              f"BY BOOK  (config: {config['name']} · "
              f"{len(measured)} measured, {len(uncovered)} uncovered)",
              "=" * 78,
              f"{'book':<24}{'n':>4}{'top-1':>11}{'top-3':>11}"
              f"{'rec@8':>11}{'MRR':>8}"]
    for book_id in measured:
        book = books[book_id]
        result = score([q["id"] for q in book.queries], ranks)
        lines.append(
            f"{_label(book_id, ingested[book_id]):<24}{result.n:>4}"
            f"{_rate(result.top1, result.n):>11}"
            f"{_rate(result.top3, result.n):>11}"
            f"{_rate(result.recall, result.n):>11}"
            f"{result.mrr:>8.3f}")
    for book_id in uncovered:
        lines.append(f"{_label(book_id, ingested[book_id]):<24}"
                     f"{'—':>4}   no gold coverage")
    for book_id in sets.orphaned:
        if keep(book_id):
            lines.append(f"{_label(book_id, books[book_id].title):<24}"
                         f"{'—':>4}   orphaned gold — book not ingested")

    # ---- section 2: book x kind, top-1
    kinds = sorted(gold.KINDS)
    lines += ["", "=" * 78,
              f"BY BOOK x KIND  (top-1, config: {config['name']})",
              "=" * 78,
              f"{'book':<24}" + "".join(f"{k[:13]:>15}" for k in kinds)]
    for book_id in measured:
        book = books[book_id]
        cells = ""
        for kind in kinds:
            ids = [q["id"] for q in book.queries if q["kind"] == kind]
            if not ids:
                cells += f"{'—':>15}"
            else:
                hits = sum(1 for qid in ids if ranks.get(qid) == 1)
                cells += f"{f'{hits}/{len(ids)}':>15}"
        lines.append(f"{_label(book_id, ingested[book_id]):<24}{cells}")

    # ---- section 3: the whole ablation, per book
    lines += ["", "=" * 78, "ABLATION BY BOOK", "=" * 78]
    for book_id in measured:
        book = books[book_id]
        ids = [q["id"] for q in book.queries]
        lines += ["", f"{_label(book_id, ingested[book_id], 40)}  n={len(ids)}",
                  f"  {'config':<18}{'top-1':>8}{'top-3':>8}"
                  f"{'rec@8':>8}{'MRR':>8}"]
        for name, config_ranks in results.items():
            result = score(ids, config_ranks)
            lines.append(
                f"  {name:<18}{result.top1 / result.n:>7.0%}"
                f"{result.top3 / result.n:>8.0%}"
                f"{result.recall / result.n:>8.0%}"
                f"{result.mrr:>8.3f}")

    return "\n".join(lines)
