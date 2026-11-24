"""Which of two concepts survives a merge — pure, no store."""
from __future__ import annotations

from domain.annotation.resolution import CONCEPT_VERDICTS, ConceptLabel, canonical


def _label(id: int, books: int, fragments: int) -> ConceptLabel:
    return ConceptLabel(id=id, key=f"k{id}", label_en=f"L{id}", label_pt="",
                        books=books, fragments=fragments, quotes=())


def test_canonical_prefers_wider_concept() -> None:
    wide, narrow = _label(9, books=3, fragments=4), _label(1, books=1, fragments=40)
    assert canonical(narrow, wide) == (wide, narrow)
    assert canonical(wide, narrow) == (wide, narrow)

    more, fewer = _label(9, books=2, fragments=7), _label(1, books=2, fragments=3)
    assert canonical(fewer, more) == (more, fewer)

    low, high = _label(2, books=2, fragments=3), _label(5, books=2, fragments=3)
    assert canonical(high, low) == (low, high)


def test_verdict_vocabulary() -> None:
    assert CONCEPT_VERDICTS == ("same", "broader", "narrower", "related", "distinct")
