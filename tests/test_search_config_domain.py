"""SearchParams: the knobs of a retrieval configuration, as pure data."""
from __future__ import annotations

from dataclasses import replace

import pytest

import presentation.strategies
from domain.retrieval.search_config import SearchParams

ACTIVE = SearchParams.of(("dense", "lexical"), {"dense": 1.0, "sparse": 1.0, "lexical": 1.2},
                         60, 0.05, 12)


def test_params_round_trip_through_a_dict():
    assert SearchParams.from_dict(ACTIVE.to_dict()) == ACTIVE
    assert ACTIVE.to_dict()["weights"] == {"dense": 1.0, "lexical": 1.2, "sparse": 1.0}


def test_validation_names_every_problem():
    bad = SearchParams.of(("dense", "dense", "graph"), {"dense": -1}, 0, 2.0, 0)
    assert len(bad.validate()) == 6


def test_a_weight_for_an_unknown_strategy_is_a_problem():
    bad = SearchParams.of(("dense",), {"dense": 1.0, "grpah": 1.0}, 60, 0.05, 12)
    assert bad.validate() == [
        "weight for unknown strategy 'grpah' — known: dense, sparse, lexical"]


def test_a_valid_configuration_has_no_problem():
    assert ACTIVE.validate() == []


def test_a_single_strategy_key_ignores_weights_and_k():
    a = SearchParams.of(("dense",), {"dense": 1.0}, 60, 0.05, 12)
    assert a.key() == replace(a, rrf_k=30, weights=(("dense", 5.0),)).key()


def test_a_missing_field_in_a_dict_is_a_key_error():
    d = ACTIVE.to_dict()
    del d["rrf_k"]
    with pytest.raises(KeyError):
        SearchParams.from_dict(d)


def test_parse_strategy_names_is_still_reachable_from_presentation():
    assert presentation.strategies.parse_strategy_names(" Dense,lexical ") == ["dense", "lexical"]
    assert presentation.strategies.KNOWN == ("dense", "sparse", "lexical")
    assert presentation.strategies.DEFAULT == ["dense", "lexical"]
