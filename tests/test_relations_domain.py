"""Pure pieces of the relation domain."""
from __future__ import annotations

from domain.relations.drafts import (
    ClaimRef, Side, claims_fingerprint, pair_key, shared_concepts, split_pair_key,
)


def _claim(id: int, concepts=(1,)) -> ClaimRef:
    return ClaimRef(id=id, book_id=1, path="1.p1", text_pt="t", stance="asserts",
                    speaker="author", speaker_name="", quote="q",
                    concept_ids=frozenset(concepts),
                    concept_labels=tuple((c, f"C{c}") for c in sorted(concepts)))


def _side(book_id: int, *claims: ClaimRef) -> Side:
    return Side(book_id=book_id, path="1.p1", text="text", breadcrumb="",
                authors=(), claims=tuple(claims))


def test_fingerprint_changes_with_claims() -> None:
    a, b = _side(1, _claim(10), _claim(11)), _side(2, _claim(20))
    same = claims_fingerprint(_side(1, _claim(11), _claim(10)), _side(2, _claim(20)))
    assert claims_fingerprint(a, b) == same
    assert claims_fingerprint(a, _side(2, _claim(20), _claim(21))) != same
    assert claims_fingerprint(a, _side(2, _claim(22))) != same


def test_pair_key_round_trips() -> None:
    a, b = _side(11, _claim(1)), _side(2680, _claim(2))
    assert pair_key(a, b) == "11:1.p1|2680:1.p1"
    assert split_pair_key(pair_key(a, b)) == (11, "1.p1", 2680, "1.p1")


def test_shared_concepts_names_only_common_ones() -> None:
    a = _side(1, _claim(1, concepts=(5, 6)))
    b = _side(2, _claim(2, concepts=(6, 7)))
    assert shared_concepts(a, b) == ("C6",)


def test_fingerprint_changes_when_a_claims_concepts_change() -> None:
    # A later concept merge can make two claims share a concept they did not
    # share when the pair was judged: the pair must be judged again.
    a, b = _side(1, _claim(10, concepts=(1,))), _side(2, _claim(20, concepts=(2,)))
    merged = _side(2, _claim(20, concepts=(1,)))
    assert claims_fingerprint(a, b) != claims_fingerprint(a, merged)
