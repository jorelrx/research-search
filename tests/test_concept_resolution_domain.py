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


def test_same_label_pt_pairs_ignore_blank_and_accents() -> None:
    from domain.annotation.resolution import ConceptLabel, same_label_pt_pairs

    def label(id, pt):
        return ConceptLabel(id=id, key=f"k{id}", label_en=f"L{id}", label_pt=pt,
                            books=1, fragments=1, quotes=())

    labels = [label(5, "Vontade"), label(2, "vontade "), label(9, "Vontáde"),
              label(1, ""), label(3, ""), label(4, "hábito"), label(7, "   ")]
    assert same_label_pt_pairs(labels) == [(2, 5), (2, 9), (5, 9)]
