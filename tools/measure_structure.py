"""How much of the acervo sits under a division title that discriminates.

The breadcrumb a fragment carries is `book title > ... > division title`. Its
value as retrieval signal is inverse to how much text shares it: a division
holding one fragment nearly identifies it, a division holding forty identifies
nothing.

This measures that distribution over the corpus actually ingested, because the
answer is a property of the books, not of the code. Read it before deciding
whether to put the breadcrumb into the embedded text — where the number is
high, that prefix is a constant and cannot separate anything.
"""
from __future__ import annotations

import argparse
import collections

FLAT_THRESHOLD = 10


def rows() -> list[tuple]:
    from infrastructure.persistence.postgres.connection import connect

    with connect() as connection, connection.cursor() as cursor:
        cursor.execute(
            """
            select f.book_id, b.title, f.division_path, f.division_title,
                   count(*) as fragments
            from fragment f join book b on b.id = f.book_id
            where f.indexable
            group by f.book_id, b.title, f.division_path, f.division_title
            order by f.book_id, count(*) desc
            """
        )
        return cursor.fetchall()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--threshold", type=int, default=FLAT_THRESHOLD,
                        help="fragments per division above which the breadcrumb "
                             "is treated as non-discriminating")
    args = parser.parse_args()

    data = rows()
    if not data:
        print("acervo is empty")
        return 1

    per_book: dict[int, list] = collections.defaultdict(list)
    titles: dict[int, str] = {}
    for book_id, book_title, _path, division_title, fragments in data:
        per_book[book_id].append((division_title, fragments))
        titles[book_id] = book_title

    print(f"{'id':>6}  {'book':<34} {'divs':>5} {'frags':>6} {'f/div':>6} "
          f"{'worst':>6} {'flat%':>6}")
    print("-" * 78)

    grand_total = grand_flat = 0
    for book_id in sorted(per_book, key=lambda b: -sum(f for _, f in per_book[b])):
        divisions = per_book[book_id]
        total = sum(fragments for _, fragments in divisions)
        worst = max(fragments for _, fragments in divisions)
        flat = sum(f for _, f in divisions if f > args.threshold)
        grand_total += total
        grand_flat += flat
        print(f"{book_id:>6}  {titles[book_id][:34]:<34} {len(divisions):>5} "
              f"{total:>6} {total / len(divisions):>6.1f} {worst:>6} "
              f"{flat / total * 100:>5.0f}%")

    print("-" * 78)
    print(f"corpus: {grand_total} indexable fragments in "
          f"{sum(len(d) for d in per_book.values())} divisions across "
          f"{len(per_book)} books")
    print(f"in a division of more than {args.threshold} fragments: "
          f"{grand_flat} ({grand_flat / grand_total * 100:.0f}%)")
    print()
    print("  That percentage is the share of the acervo where a breadcrumb")
    print("  prefix would be a near-constant, and therefore the share it")
    print("  cannot help. Late chunking is the alternative that does not")
    print("  depend on a division title existing.")

    # Degenerate case: the division title merely repeats the book title, so the
    # prefix spends tokens doubling the weight of the very signal that causes
    # the wrong-book failure.
    degenerate = [
        (book_id, titles[book_id], division_title, fragments)
        for book_id, divisions in per_book.items()
        for division_title, fragments in divisions
        if division_title and division_title.strip().casefold()
        == titles[book_id].strip().casefold()
    ]
    if degenerate:
        print(f"\nDEGENERATE — division title repeats the book title ({len(degenerate)})")
        print("-" * 78)
        for book_id, book_title, _division, fragments in sorted(
                degenerate, key=lambda row: -row[3]):
            print(f"  {book_id:>6}  {fragments:>5} fragments  {book_title[:46]}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
