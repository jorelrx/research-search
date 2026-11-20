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
from typing import Protocol

import by_book
import gold

# `evaluate.py` decides what counts as a hit; the same normalisation has to
# decide what counts as present, or the verifier and the harness disagree.
_CURLY = "’‘“”"
_STRAIGHT = "''\"\""


@dataclass(frozen=True)
class Problem:
    query_id: str
    check: str
    severity: str  # "error" | "warning"
    message: str


class Corpus(Protocol):
    """What the checks need to know about the ingested books."""

    def books(self) -> set[int]: ...
    def books_containing(self, text: str) -> set[int]: ...
    def lexeme_count(self, text: str, fts_config: str) -> int: ...
    def divisions_titled(self, book_id: int, title: str) -> int: ...
    def missing_paths(self, keys: list[str]) -> list[str]: ...


class PostgresCorpus:
    """Implements Corpus over the acervo's own tables."""

    def books(self) -> set[int]:
        return {row[0] for row in self._query("select id from book")}

    def books_containing(self, text: str) -> set[int]:
        # `position` rather than ILIKE: the gold set may contain % or _, and
        # escaping them is a bug waiting to happen.
        rows = self._query(
            """
            select distinct book_id from fragment
            where indexable
              and position(lower(translate(%(needle)s, %(curly)s, %(straight)s))
                           in lower(translate(text, %(curly)s, %(straight)s))) > 0
            """,
            {"needle": text, "curly": _CURLY, "straight": _STRAIGHT},
        )
        return {row[0] for row in rows}

    def lexeme_count(self, text: str, fts_config: str) -> int:
        """How many lexemes survive the dictionary — the stopword measure.

        `LexicalStrategy` searches `tsv`, built as
        `to_tsvector(fts_config, unaccent(text))`. Asking the same question of a
        candidate phrase says how much of it that half of the search can even
        see: "If it be not fitting, do it not" keeps one lexeme out of eight
        words, which is what makes it a `phrase_stopword`.
        """
        rows = self._query(
            """
            select coalesce(array_length(tsvector_to_array(
                       to_tsvector(%(cfg)s::regconfig, unaccent(%(text)s))), 1), 0)
            """,
            {"cfg": fts_config, "text": text},
        )
        return int(rows[0][0])

    def divisions_titled(self, book_id: int, title: str) -> int:
        rows = self._query(
            """
            select count(*) from division
            where book_id = %(book)s
              and lower(translate(title, %(curly)s, %(straight)s))
                = lower(translate(%(title)s, %(curly)s, %(straight)s))
            """,
            {"book": book_id, "title": title,
             "curly": _CURLY, "straight": _STRAIGHT},
        )
        return int(rows[0][0])

    def missing_paths(self, keys: list[str]) -> list[str]:
        if not keys:
            return []
        # Compared as the composed key: Postgres rejects a tuple-valued ANY()
        # with "input of anonymous composite types is not implemented".
        rows = self._query(
            """
            select book_id || ':' || path from fragment
            where indexable and (book_id || ':' || path) = ANY(%(keys)s)
            """,
            {"keys": list(keys)},
        )
        present = {row[0] for row in rows}
        return [key for key in keys if key not in present]

    @staticmethod
    def _query(sql: str, params: dict | None = None) -> list[tuple]:
        from infrastructure.persistence.postgres.connection import connect

        with connect() as connection, connection.cursor() as cursor:
            cursor.execute(sql, params or {})
            return cursor.fetchall()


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
    parser.add_argument("--books", type=Path, default=gold.BOOKS,
                        help="the gold set directory (one file per book)")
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
