"""The relation audit sheet: a stratified, reproducible sample, and a score
that refuses a sheet with relations nobody judged."""
from __future__ import annotations

from audit_relations import score, stratified_sample


def _rows():
    counts = {"agrees": 30, "opposes": 5, "refines": 20, "answers": 0}
    return [{"id": f"{rel}-{i}", "relation": rel}
            for rel, n in counts.items() for i in range(n)]


def test_sample_is_stratified_and_reproducible() -> None:
    first = stratified_sample(_rows(), 40, seed=20261122)
    by = {}
    for row in first:
        by[row["relation"]] = by.get(row["relation"], 0) + 1
    assert by == {"agrees": 10, "opposes": 5, "refines": 10}
    assert stratified_sample(_rows(), 40, seed=20261122) == first
    assert stratified_sample(_rows(), 40, seed=1) != first


def test_score_refuses_unjudged_sheet() -> None:
    sheet = {"items": [{"relation": "agrees", "human": "agree"},
                       {"relation": "opposes", "human": None}]}
    result = score(sheet)
    assert result["unjudged"] == 1 and result["complete"] is False


def test_score_counts_agreement_per_relation() -> None:
    sheet = {"items": [{"relation": "agrees", "human": "agree"},
                       {"relation": "agrees", "human": "disagree"},
                       {"relation": "opposes", "human": "agree"}]}
    result = score(sheet)
    assert result["complete"] is True and result["agreement"] == 2 / 3
    assert result["by_relation"] == {"agrees": {"judged": 2, "agree": 1},
                                     "opposes": {"judged": 1, "agree": 1}}
