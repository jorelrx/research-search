"""The gold set is data the ablation trusts blindly — so check its shape here.

`tools/evaluate.py` raises on an unknown expectation and silently reports a
question as a miss if its id is duplicated (the second entry overwrites the
first in the per-query dict). Both are cheap to catch before a capture pass
that costs minutes.

What this cannot check without a database is whether a `contains` string really
occurs in the corpus; that is verified by hand when a query is added, and the
ablation surfaces it anyway — a literal that occurs nowhere misses in every
single configuration, which is a very visible row.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

GOLD = Path(__file__).resolve().parents[1] / "tests" / "gold" / "queries.json"
DATA = json.loads(GOLD.read_text(encoding="utf-8"))
QUERIES = DATA["queries"]


def test_ids_are_unique() -> None:
    ids = [query["id"] for query in QUERIES]

    assert len(ids) == len(set(ids)), "a duplicate id silently drops a question"


@pytest.mark.parametrize("query", QUERIES, ids=lambda q: q["id"])
def test_query_is_well_formed(query: dict) -> None:
    assert query["kind"] in DATA["corpus"]["kinds"]
    assert query["question"].strip()
    assert len(query["expect"]) == 1, "one expectation per query, or the first wins"
    assert next(iter(query["expect"])) in {"contains", "division", "paths"}


@pytest.mark.parametrize(
    "query",
    [q for q in QUERIES if "division" in q["expect"] or "paths" in q["expect"]],
    ids=lambda q: q["id"],
)
def test_structural_expectations_name_a_book_in_the_corpus(query: dict) -> None:
    books = set(DATA["corpus"]["books"])
    if "division" in query["expect"]:
        assert query["expect"]["division"][0] in books
    else:
        assert {int(p.split(":")[0]) for p in query["expect"]["paths"]} <= books


@pytest.mark.parametrize(
    "query", [q for q in QUERIES if q["kind"] == "spelling_drift"], ids=lambda q: q["id"]
)
def test_spelling_drift_asks_in_an_orthography_the_corpus_does_not_use(
    query: dict,
) -> None:
    """The point of the kind: no literal match is available to fall back on.

    If the modern spelling also occurred in the corpus, `lexical` would answer
    it outright and the query would measure nothing about spelling drift.
    """
    modern = {"agregado", "teoria", "seminário", "ópera", "filósofos"}
    asked = set(query["question"].lower().replace(",", " ").split())

    assert asked & modern, f"{query['id']} carries no modern-spelling token"
