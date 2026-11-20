"""Echoes: the derived edge between two fragments of different books.

Pure data and one pure function. Stdlib only, like every other domain module —
what produces the hits (Qdrant) and what stores the edges (Neo4j) are both
infrastructure's problem.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class WindowHit:
    """One neighbour found for one retrieval window.

    Keys are fragment keys (`"{book_id}:{path}"`), not point ids: the window
    index has already served its purpose by the time a hit exists.
    """
    src_key: str
    dst_key: str
    score: float


@dataclass(frozen=True)
class Echo:
    """One edge, one pair of fragments, the best score observed between them."""
    src_key: str
    dst_key: str
    score: float


def book_of(key: str) -> int:
    """`"2680:2.1.p3"` -> `2680`."""
    return int(key.split(":", 1)[0])


def aggregate(hits: Iterable[WindowHit]) -> list[Echo]:
    """Window-level hits -> one edge per fragment pair.

    Drops same-book hits, collapses the symmetric pair into a single edge
    oriented by the lower book id, and keeps the highest score seen for the
    pair. The orientation carries no meaning; it exists so that A->B and B->A
    cannot both be written, which would double the graph and distort every
    community count.
    """
    best: dict[tuple[str, str], float] = {}
    for hit in hits:
        if book_of(hit.src_key) == book_of(hit.dst_key):
            continue
        pair = ((hit.src_key, hit.dst_key)
                if book_of(hit.src_key) < book_of(hit.dst_key)
                else (hit.dst_key, hit.src_key))
        if hit.score > best.get(pair, -1.0):
            best[pair] = hit.score
    edges = [Echo(src, dst, score) for (src, dst), score in best.items()]
    # Sorted so that two runs over the same corpus produce byte-identical
    # output — the derivability test in the last task depends on it.
    edges.sort(key=lambda e: (-e.score, e.src_key, e.dst_key))
    return edges
