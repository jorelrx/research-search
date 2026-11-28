"""Calibrate `gap_merge_score` against the bad-answer reports (spec 6.4).

Encodes the raw `query` of every record of `dados/respostas_ruins.jsonl` (not
deduplicated) with BGE-M3, then, for each threshold, groups them oldest first
through the real `GroupGaps` over in-memory stores, and reports how the
groups line up with the records' `tema`. No LLM, no books, no database:

    $env:PYTHONPATH = 'src;tools'
    python tools/calibrate_gaps.py
    python tools/calibrate_gaps.py --from 0.70 --to 0.90 --step 0.02

The spec's check: the records of "O que é a ética?" fall in one gap.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from application.growth.group_gaps import GroupGaps  # noqa: E402
from domain.growth.gaps import GapCentroid, cosine  # noqa: E402
from domain.growth.records import SearchRecord  # noqa: E402

CHECK_TEMA = "O que é a ética?"


@dataclass
class MemoryLog:
    records: list[SearchRecord]

    def bad_unassigned(self) -> list[SearchRecord]:
        return list(self.records)


@dataclass
class MemoryGaps:
    centroids: dict[int, GapCentroid] = field(default_factory=dict)
    members: dict[int, int] = field(default_factory=dict)   # search id -> gap id

    def open_centroids(self) -> list[GapCentroid]:
        return list(self.centroids.values())

    def create(self, search_id: int, label: str, centroid: list[float],
               origin: str = "demand", state: str = "open",
               diagnosis: str | None = None) -> int:
        gap_id = len(self.centroids) + 1
        self.centroids[gap_id] = GapCentroid(gap_id, list(centroid), 1)
        self.members[search_id] = gap_id
        return gap_id

    def attach(self, gap_id: int, search_id: int, centroid: list[float], size: int) -> None:
        self.centroids[gap_id] = GapCentroid(gap_id, centroid, size)
        self.members[search_id] = gap_id


@dataclass
class CachedEncoder:
    vectors: dict[str, list[float]]

    def dense(self, text: str) -> list[float]:
        return self.vectors[text]


def load(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]
    rows = [r for r in rows if isinstance(r.get("query"), str) and r["query"].strip()]
    return sorted(rows, key=lambda r: r.get("ts", ""))           # oldest first, as GroupGaps


def measure(rows: list[dict], encoder: CachedEncoder, threshold: float) -> dict:
    records = [SearchRecord(question=r["query"], params={}, hits=[], took_ms=0, status=200,
                            id=i) for i, r in enumerate(rows, start=1)]
    gaps = MemoryGaps()
    GroupGaps(log=MemoryLog(records), gaps=gaps, encoder=encoder)(threshold)
    by_tema: dict[str, set[int]] = defaultdict(set)
    by_gap: dict[int, set[str]] = defaultdict(set)
    check_per_gap: Counter = Counter()
    for record, row in zip(records, rows):
        gap_id = gaps.members[record.id]
        by_tema[row["tema"]].add(gap_id)
        by_gap[gap_id].add(row["tema"])
        if row["tema"] == CHECK_TEMA:
            check_per_gap[gap_id] += 1
    return {
        "threshold": threshold,
        "gaps": len(by_gap),
        # A tema whose records all ended in one gap (a giant gap makes every
        # tema "pure": read it next to `mixed_gaps` and `widest`).
        "pure_temas": sum(len(g) == 1 for g in by_tema.values()),
        "temas": len(by_tema),
        "mixed_gaps": sum(len(t) > 1 for t in by_gap.values()),
        "widest": max(len(t) for t in by_gap.values()),
        "check_gaps": len(by_tema.get(CHECK_TEMA, set())),
        "check_largest": max(check_per_gap.values(), default=0),
        "mixes": sorted(sorted(t) for t in by_gap.values() if len(t) > 1),
    }


def _spread(rows: list[dict], encoder: CachedEncoder) -> str:
    """How close the check tema's queries are to each other, and to the rest."""
    inside = [encoder.dense(r["query"]) for r in rows if r["tema"] == CHECK_TEMA]
    outside = [encoder.dense(r["query"]) for r in rows if r["tema"] != CHECK_TEMA]
    pairs = [cosine(a, b) for i, a in enumerate(inside) for b in inside[i + 1:]]
    if not pairs:
        return f"{CHECK_TEMA!r}: fewer than two records"
    best_in = [max(cosine(a, b) for j, b in enumerate(inside) if j != i)
               for i, a in enumerate(inside)]
    best_out = [max(cosine(a, b) for b in outside) for a in inside]
    return (f"{CHECK_TEMA!r}: pairwise cosine min {min(pairs):.3f} "
            f"median {statistics.median(pairs):.3f} max {max(pairs):.3f}; "
            f"nearest same-tema median {statistics.median(best_in):.3f}, "
            f"nearest other-tema median {statistics.median(best_out):.3f}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Calibrate gap_merge_score.")
    parser.add_argument("--file", type=Path, default=ROOT / "dados" / "respostas_ruins.jsonl")
    parser.add_argument("--from", dest="start", type=float, default=0.70)
    parser.add_argument("--to", dest="stop", type=float, default=0.90)
    parser.add_argument("--step", type=float, default=0.02)
    parser.add_argument("--mixes", action="store_true", help="list the temas each mixed gap holds")
    args = parser.parse_args(argv)

    rows = load(args.file)
    from infrastructure.embeddings.bge_m3 import BgeM3
    model = BgeM3()
    # One encode per question, as `QuestionEncoder.dense` does in the cycle.
    encoder = CachedEncoder({q: model.encode_query(q)[0] for q in dict.fromkeys(
        r["query"] for r in rows)})

    temas = Counter(r["tema"] for r in rows)
    print(f"{len(rows)} records, {len(encoder.vectors)} distinct queries, {len(temas)} temas; "
          f"{CHECK_TEMA!r}: {temas.get(CHECK_TEMA, 0)} records")
    print(f"{'score':>6} {'gaps':>5} {'pure temas':>11} {'mixed gaps':>11} {'widest':>7} "
          f"{'ética in':>9} {'ética max':>10}")
    results = []
    steps = round((args.stop - args.start) / args.step)
    for i in range(steps + 1):
        r = measure(rows, encoder, round(args.start + i * args.step, 4))
        results.append(r)
        print(f"{r['threshold']:>6.2f} {r['gaps']:>5} {r['pure_temas']:>5}/{r['temas']:<5} "
              f"{r['mixed_gaps']:>11} {r['widest']:>7} {r['check_gaps']:>9} "
              f"{r['check_largest']:>10}")
    if args.mixes:
        for r in results:
            for mix in r["mixes"]:
                print(f"  {r['threshold']:.2f} mixes: " + " | ".join(mix))
    print(_spread(rows, encoder))
    shared = [q for q, n in Counter(r["query"] for r in rows).items() if n > 1]
    for q in shared:
        print(f"same query under {sorted({r['tema'] for r in rows if r['query'] == q})}: {q!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
