"""Checks every gold-set anchor still holds against the corpus actually ingested.

`tests/test_gold_set.py` covers the shape of the file without a database. This
covers what it cannot: whether the literal string, the chapter title or the
fragment path a question points at is still there.

The anchors were verified by hand, once, before the file was written. Nothing
re-verified them since, so a re-chunked book or a renamed division breaks one
in silence and the question then counts as a retrieval failure forever.
"""
from __future__ import annotations

import argparse
import collections
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import by_book                                                  # noqa: E402
import gold                                                     # noqa: E402
from domain.evaluation.ports import GoldCorpus                  # noqa: E402
from infrastructure.persistence.postgres.repositories.gold_corpus import (  # noqa: E402,F401
    _CURLY, _STRAIGHT, PostgresGoldCorpus,
)

# The verifier's historical names for the port and its Postgres adapter.
Corpus = GoldCorpus
PostgresCorpus = PostgresGoldCorpus


@dataclass(frozen=True)
class Problem:
    query_id: str
    check: str
    severity: str  # "error" | "warning"
    message: str


def exit_code(problems: list[Problem]) -> int:
    """Errors fail the command; warnings are reported and tolerated."""
    return 1 if any(problem.severity == "error" for problem in problems) else 0


def corpus_problems(covered: set[int], corpus: Corpus) -> list[Problem]:
    """Whether the acervo holds the books the gold set was written against.

    Asymmetric on purpose. A covered book that is not ingested is an error: its
    questions cannot be answered and count as retrieval failures forever. An
    ingested book with no gold file is a warning: it is the work queue, and an
    acervo always runs ahead of its gold set.

    The three-way split is `by_book.coverage()`'s job, not this function's —
    recomputing `covered - present` here as well as in the report let the two
    definitions of "covered" drift apart (`by_book.py:122`'s empty-`queries`
    guard was not mirrored here until they were unified).
    """
    sets = by_book.coverage(ingested=corpus.books(), covered=covered)
    problems: list[Problem] = []
    if sets.orphaned:
        problems.append(Problem(
            "", "corpus", "error",
            f"gold set covers {len(sets.orphaned)} book(s) not ingested: "
            f"{', '.join(str(b) for b in sets.orphaned)} - every question "
            f"about them misses for a reason that is not retrieval"))
    if sets.uncovered:
        problems.append(Problem(
            "", "corpus", "warning",
            f"{len(sets.uncovered)} ingested book(s) have no gold file: "
            f"{', '.join(str(b) for b in sets.uncovered)} - nothing measures "
            f"whether search serves them"))
    return problems


def anchor_problems(queries: list[dict], corpus: Corpus) -> list[Problem]:
    """Every broken or loose anchor in the gold set, in load order."""
    problems: list[Problem] = []
    for query in queries:
        expect = query["expect"]
        if "contains" in expect:
            found = corpus.books_containing(expect["contains"])
            if not found:
                problems.append(Problem(
                    query["id"], "contains", "error",
                    f"literal not found in any indexable fragment: "
                    f"{expect['contains']!r}"))
            elif len(found) > 1:
                books = ", ".join(str(book) for book in sorted(found))
                problems.append(Problem(
                    query["id"], "contains", "warning",
                    f"literal occurs in {len(found)} books: {books}"))
        elif "division" in expect:
            book_id, title = expect["division"]
            matches = corpus.divisions_titled(book_id, title)
            if matches == 0:
                problems.append(Problem(
                    query["id"], "division", "error",
                    f"no division titled {title!r} in book {book_id}"))
            elif matches > 1:
                # Not broken, loose: `satisfies` matches the title as a string,
                # so a hit in any of them counts.
                problems.append(Problem(
                    query["id"], "division", "warning",
                    f"{matches} divisions titled {title!r} in book {book_id} - "
                    f"the expectation accepts all of them"))
        elif "paths" in expect:
            missing = corpus.missing_paths(list(expect["paths"]))
            if missing:
                problems.append(Problem(
                    query["id"], "paths", "error",
                    f"{len(missing)} of {len(expect['paths'])} paths gone: "
                    f"{', '.join(missing)}"))
    return problems


def balance(queries: list[dict]) -> str:
    """Counts per kind and per anchored book — a target to write against, never a failure."""
    kinds = collections.Counter(query["kind"] for query in queries)
    books: collections.Counter = collections.Counter()
    for query in queries:
        expect = query["expect"]
        if "division" in expect:
            books[expect["division"][0]] += 1
        elif "paths" in expect:
            for path in expect["paths"]:
                books[int(path.split(":", 1)[0])] += 1
                break
        else:
            books["(contains - book not declared)"] += 1

    lines = [f"{len(queries)} questions", "", "  by kind"]
    lines += [f"    {kind:<18} {count:>4}" for kind, count in kinds.most_common()]
    lines += ["", "  by anchored book"]
    lines += [f"    {str(book):<18} {count:>4}" for book, count in books.most_common()]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--books", type=Path, default=None,
                        help="one gold directory (one file per book); default: "
                             "the hand-written set plus the growth books'")
    parser.add_argument("--quiet", action="store_true",
                        help="problems only, no balance tables")
    args = parser.parse_args()

    try:
        queries = gold.load_required(args.books)
    except gold.GoldError as error:
        parser.error(str(error))
    covered = gold.covered_books(args.books)
    corpus = PostgresCorpus()
    problems = corpus_problems(covered, corpus) + anchor_problems(queries, corpus)

    errors = [p for p in problems if p.severity == "error"]
    warnings = [p for p in problems if p.severity == "warning"]

    for label, group in (("ERROR", errors), ("WARNING", warnings)):
        if not group:
            continue
        print(f"\n{label} ({len(group)})")
        print("-" * 78)
        for problem in group:
            print(f"  {problem.query_id:<20} {problem.check:<9} {problem.message}")

    if not problems:
        print("every anchor holds.")

    if not args.quiet:
        print(f"\nBALANCE\n{'-' * 78}")
        print(balance(queries))

    return exit_code(problems)


if __name__ == "__main__":
    sys.exit(main())
