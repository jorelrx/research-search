"""Pure rules of `/concepts/search`: one hit per concept, a stable order, and
the key `label_pt_key` stores (computed in Python, never in SQL)."""
from __future__ import annotations

from domain.annotation.anchor import concept_key
from domain.annotation.concept_search import (
    EXACT_ALIAS, EXACT_LABEL, MATCHES, PREFIX_ALIAS, PREFIX_LABEL, ConceptHit,
    best_per_concept, ordered,
)


def test_scores_order_the_matches() -> None:
    assert MATCHES == ("label", "alias", "vector")
    assert EXACT_LABEL > EXACT_ALIAS > PREFIX_LABEL > PREFIX_ALIAS


def test_best_per_concept_keeps_the_highest_score() -> None:
    best = best_per_concept([
        ConceptHit(1, "alias", 0.9), ConceptHit(1, "vector", 0.95),
        ConceptHit(2, "vector", 0.7), ConceptHit(2, "label", 0.5),
        ConceptHit(3, "vector", 0.9), ConceptHit(3, "alias", 0.9),
        ConceptHit(4, "alias", 1.0), ConceptHit(4, "label", 1.0),
    ])
    assert best[1] == ConceptHit(1, "vector", 0.95)
    assert best[2] == ConceptHit(2, "vector", 0.7)
    # ties: label > alias > vector
    assert best[3] == ConceptHit(3, "alias", 0.9)
    assert best[4] == ConceptHit(4, "label", 1.0)


def test_ordered_breaks_ties_by_books_then_claims_then_id() -> None:
    best = {i: ConceptHit(i, "label", 1.0) for i in (5, 6, 7, 8)}
    best[9] = ConceptHit(9, "vector", 0.99)
    stats = {5: (1, 10), 6: (3, 1), 7: (1, 20), 8: (1, 20), 9: (9, 99)}
    assert [h.concept_id for h in ordered(best, stats)] == [6, 7, 8, 5, 9]
    # a concept without stats sorts as (0, 0)
    assert [h.concept_id for h in ordered({1: ConceptHit(1, "label", 1.0),
                                           2: ConceptHit(2, "label", 1.0)},
                                          {2: (1, 1)})] == [2, 1]


def test_label_pt_key_edge_cases() -> None:
    # What the Python side writes into `concept.label_pt_key`; Postgres'
    # lower(unaccent(...)) differs on ligatures and ß, which is why it is
    # computed here and stored.
    assert concept_key("Straße") == "strasse"
    assert concept_key("Kinæsthetic") == "kin sthetic"
    assert concept_key("Delbœuf") == "delb uf"
    assert concept_key("ﬁnal") == "final"
    assert concept_key("  Ação  livre ") == "acao livre"
    assert concept_key("Déjà vu") == "deja vu"
