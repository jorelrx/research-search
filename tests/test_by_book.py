"""What the per-book report is allowed to claim.

Two decisions live here and nowhere else. First, a question belongs to the file
it is in, never to `anchor_books` — otherwise a question anchored to two books
would count twice and the per-book counts would not sum to the total. Second,
the report carries absolute counts, not only percentages: a book with 12
questions has a standard error near 14pp, and a bare percentage invites reading
noise as signal.
"""
from __future__ import annotations

import by_book
import gold


def test_coverage_splits_the_three_sets() -> None:
    result = by_book.coverage(ingested={11, 1656, 2680}, covered={11, 1656, 9999})

    assert result.measured == [11, 1656]
    assert result.uncovered == [2680]
    assert result.orphaned == [9999]


def test_coverage_sorts_every_set() -> None:
    result = by_book.coverage(ingested={2680, 11, 84}, covered=set())

    assert result.uncovered == [11, 84, 2680]


def test_score_counts_hits_rather_than_only_rates() -> None:
    ranks = {"a": 1, "b": 1, "c": 3, "d": 7, "e": None}

    result = by_book.score(["a", "b", "c", "d", "e"], ranks)

    assert result.n == 5
    assert result.top1 == 2
    assert result.top3 == 3
    assert result.recall == 4
    assert round(result.mrr, 3) == round((1 + 1 + 1 / 3 + 1 / 7) / 5, 3)


def test_score_of_a_book_with_no_questions_is_empty_not_a_crash() -> None:
    result = by_book.score([], {})

    assert result.n == 0
    assert result.mrr == 0.0


def test_score_ignores_ranks_belonging_to_other_books() -> None:
    """`ranks` is the whole run; a book scores only its own questions."""
    ranks = {"mine": 1, "theirs": 1}

    assert by_book.score(["mine"], ranks).n == 1


CONFIGS = [
    {"name": "dense", "strategies": ["dense"]},
    {"name": "dense+lexical", "strategies": ["dense", "lexical"]},
    {"name": "all", "strategies": ["dense", "sparse", "lexical"]},
    {"name": "all+rerank", "strategies": ["dense", "sparse", "lexical"],
     "rerank": True},
]


def test_production_config_is_what_settings_say_ships() -> None:
    config, warning = by_book.production_config(CONFIGS, "dense,lexical")

    assert config["name"] == "dense+lexical"
    assert warning is None


def test_production_config_ignores_order_and_spacing() -> None:
    config, _ = by_book.production_config(CONFIGS, " lexical , dense ")

    assert config["name"] == "dense+lexical"


def test_production_config_refuses_an_entry_carrying_extra_stages() -> None:
    """`all+rerank` fans out the same strategies as `all` but is not what a
    plain, unranked `GET /search` runs."""
    config, _ = by_book.production_config(CONFIGS, "dense,sparse,lexical")

    assert config["name"] == "all"


def test_an_unenumerated_strategy_set_warns_and_falls_back() -> None:
    """Someone exported STRATEGIES with a set the ablation does not enumerate.
    Losing the section is not worth losing the whole evaluation run."""
    config, warning = by_book.production_config(CONFIGS, "dense,structural")

    assert config["name"] == "all"
    assert "dense,structural" in warning


def test_the_fallback_skips_a_config_that_carries_extra_stages() -> None:
    """Mirrors the real CONFIGS, where "all (no floor)" precedes "all": picking
    by strategy count alone would fall back to a config built to demonstrate a
    regression."""
    configs = [
        {"name": "dense", "strategies": ["dense"]},
        {"name": "all (no floor)", "strategies": ["dense", "sparse", "lexical"],
         "sparse_floor": False},
        {"name": "all", "strategies": ["dense", "sparse", "lexical"]},
    ]

    config, warning = by_book.production_config(configs, "dense,structural")

    assert config["name"] == "all"
    assert warning is not None


def a_book(book_id: int, title: str, queries: list[dict]) -> gold.Book:
    return gold.Book(id=book_id, title=title, language="en", note="",
                     queries=tuple(queries))


def a_query(query_id: str, kind: str = "phrase") -> dict:
    return {"id": query_id, "kind": kind, "question": "q",
            "expect": {"contains": "x"}, "anchor_books": [11]}


def test_render_names_the_ingested_books_nobody_measures() -> None:
    books = {11: a_book(11, "Alice", [a_query("a")])}
    ingested = {11: "Alice", 2680: "Meditations"}
    results = {"dense+lexical": {"a": 1}}

    output = by_book.render(books, ingested, results, CONFIGS, "dense,lexical")

    assert "2680" in output
    assert "Meditations" in output
    assert "no gold coverage" in output


def test_render_shows_counts_beside_the_rate() -> None:
    books = {11: a_book(11, "Alice", [a_query("a"), a_query("b")])}
    results = {"dense+lexical": {"a": 1, "b": 4}}

    output = by_book.render(books, {11: "Alice"}, results, CONFIGS,
                            "dense,lexical")

    assert "1 (50%)" in output


def test_render_warns_when_a_covered_book_is_not_ingested() -> None:
    books = {9999: a_book(9999, "Gone", [a_query("a")])}
    results = {"dense+lexical": {"a": None}}

    output = by_book.render(books, {11: "Alice"}, results, CONFIGS,
                            "dense,lexical")

    assert "9999" in output
    assert "orphaned gold" in output


def test_render_restricted_to_one_book_leaves_the_others_out() -> None:
    books = {11: a_book(11, "Alice", [a_query("a")]),
             1656: a_book(1656, "Apology", [a_query("b")])}
    results = {"dense+lexical": {"a": 1, "b": 1}}

    output = by_book.render(books, {11: "Alice", 1656: "Apology"}, results,
                            CONFIGS, "dense,lexical", only=[1656])

    assert "Apology" in output
    assert "Alice" not in output


def test_render_names_a_book_whose_gold_file_has_no_questions() -> None:
    """A gold file with an empty `queries` list is a placeholder, not
    coverage. It must not vanish from every report section the way it did
    before `gold.covered()` learned to exclude it."""
    books = {11: a_book(11, "Alice", [a_query("a")]),
             2680: a_book(2680, "Meditations", [])}
    ingested = {11: "Alice", 2680: "Meditations"}
    results = {"dense+lexical": {"a": 1}}

    output = by_book.render(books, ingested, results, CONFIGS, "dense,lexical")

    assert "2680" in output
    assert "Meditations" in output
    assert "no gold coverage" in output


def test_book_filter_narrows_the_header_counts_to_match_the_rows() -> None:
    """`--book 99999` used to print rows for nobody above a header still
    counting the whole corpus — `0 measured, 0 uncovered` must agree with the
    zero rows actually printed."""
    books = {11: a_book(11, "Alice", [a_query("a")])}
    ingested = {11: "Alice", 2680: "Meditations"}
    results = {"dense+lexical": {"a": 1}}

    output = by_book.render(books, ingested, results, CONFIGS, "dense,lexical",
                            only=[99999])

    header = next(line for line in output.splitlines() if "measured," in line)
    assert "0 measured, 0 uncovered" in header
    assert "11" not in output
    assert "2680" not in output


def test_a_kind_the_book_has_no_questions_for_renders_as_a_dash() -> None:
    """A dash means the book has none of that kind; `0/2` means it has two and
    misses both. Collapsing them would hide the difference that matters."""
    books = {11: a_book(11, "Alice", [a_query("a", kind="phrase")])}
    results = {"dense+lexical": {"a": 1}}

    output = by_book.render(books, {11: "Alice"}, results, CONFIGS,
                            "dense,lexical")
    row = next(line for line in output.splitlines()
               if line.startswith("11 ") and "—" in line)

    assert "—" in row
