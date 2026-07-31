"""Which strategies fan out is configuration, not a hardcoded list.

Measured on the 48-question gold set (docs/medicoes/2026-07-31-ablacao.txt):
with `lexical` present, `sparse` wins one cross-lingual question and loses
another, while costing top-3 and MRR. It is off by default and turned back on
for a corpus whose languages the questions actually share.
"""
from __future__ import annotations

import pytest

from presentation.cli.strategies import build_strategies, parse_strategy_names


def test_the_default_is_dense_plus_lexical():
    assert parse_strategy_names("dense,lexical") == ["dense", "lexical"]


def test_spaces_and_case_do_not_matter():
    assert parse_strategy_names(" Dense , Sparse ") == ["dense", "sparse"]


def test_an_empty_setting_falls_back_to_the_default():
    assert parse_strategy_names("") == ["dense", "lexical"]


def test_an_unknown_name_is_refused_by_name():
    with pytest.raises(ValueError, match="colbert"):
        parse_strategy_names("dense,colbert")


def test_a_duplicate_is_kept_once():
    assert parse_strategy_names("dense,dense,lexical") == ["dense", "lexical"]


def test_built_strategies_answer_to_the_names_asked_for():
    built = build_strategies(["dense", "sparse", "lexical"])

    assert [s.name for s in built] == ["dense", "sparse", "lexical"]


def test_the_order_asked_for_is_preserved():
    """RRF is order-independent, but --explain and the panel read better
    when the list matches what the operator configured."""
    built = build_strategies(["lexical", "dense"])

    assert [s.name for s in built] == ["lexical", "dense"]
