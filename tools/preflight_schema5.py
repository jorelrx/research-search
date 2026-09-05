"""Pre-flight for schema 5.0: what the new foreign keys would refuse.

Run against the database `main` uses BEFORE rewriting schema.sql. Two of the
checks are gates — a non-zero count means a parsing bug to fix, not a foreign
key to loosen. The vocabulary dump is what the lookup seeds must cover, and the
id list is what Task 15 reingests (after `acervo infra reset` there is nowhere
left to read it from).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from infrastructure.persistence.postgres.connection import connect  # noqa: E402

ORPHAN_FRAGMENTS = """
SELECT count(*) FROM fragment f
  LEFT JOIN division d ON (d.book_id, d.path) = (f.book_id, f.division_path)
 WHERE d.path IS NULL
"""

ORPHAN_PARENTS = """
SELECT count(*) FROM division c
  LEFT JOIN division p ON (p.book_id, p.path) = (c.book_id, c.parent_path)
 WHERE c.parent_path IS NOT NULL AND p.path IS NULL
"""

VOCABULARY = {
    "division.role":     "SELECT DISTINCT role FROM division ORDER BY 1",
    "division.type":     "SELECT DISTINCT type FROM division ORDER BY 1",
    "division.voice":    "SELECT DISTINCT voice FROM division ORDER BY 1",
    "fragment.type":     "SELECT DISTINCT type FROM fragment ORDER BY 1",
    "fragment.role":     "SELECT DISTINCT role FROM fragment ORDER BY 1",
    "fragment.voice":    "SELECT DISTINCT voice FROM fragment ORDER BY 1",
    "fragment.language": "SELECT DISTINCT language FROM fragment ORDER BY 1",
    "book_author.contribution": "SELECT DISTINCT contribution FROM book_author ORDER BY 1",
    "job.kind":          "SELECT DISTINCT kind FROM job ORDER BY 1",
    "job.state":         "SELECT DISTINCT state FROM job ORDER BY 1",
    "ingestion.stage":   "SELECT DISTINCT stage FROM ingestion ORDER BY 1",
    "ingestion.status":  "SELECT DISTINCT status FROM ingestion ORDER BY 1",
}


def main() -> int:
    failed = False
    with connect() as connection:
        for label, sql in (("fragments with no division", ORPHAN_FRAGMENTS),
                           ("divisions with a missing parent", ORPHAN_PARENTS)):
            count = connection.execute(sql).fetchone()[0]
            mark = "FAIL" if count else "ok  "
            print(f"[{mark}] {label}: {count}")
            failed = failed or bool(count)

        print("\nvocabulary in use (every value must be seeded in schema.sql):")
        for label, sql in VOCABULARY.items():
            values = [row[0] for row in connection.execute(sql).fetchall()]
            print(f"  {label:28} {values}")

        ids = [row[0] for row in connection.execute(
            "SELECT id FROM book ORDER BY id").fetchall()]

    out = Path(__file__).resolve().parents[1] / "dados" / "reingest_ids.txt"
    out.write_text("\n".join(str(i) for i in ids) + "\n", encoding="utf-8")
    print(f"\n{len(ids)} book ids written to {out}")

    if failed:
        print("\nA gate failed. Fix the parsing bug before writing the DDL — "
              "a structural foreign key must not be loosened to accommodate it.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
