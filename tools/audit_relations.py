"""A human audit of the relations between claims.

Draw a sheet (read-only; writes a JSON file under tests/gold/relations/):

    python tools/audit_relations.py --sample 40 --seed 20261122

`sample` relations split evenly over the kinds (a kind with few leaves its
share to the others), drawn with a fixed seed, each with
both passages in full and both claims, and `"human": null`. A person sets
`human` to "agree" or "disagree" on every item, then:

    python tools/audit_relations.py --score tests/gold/relations/audit-<date>.json

prints the agreement (agree / judged) overall and by relation, and exits 1
while any item is still unjudged. Fase 3 is done at >= 80%.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from domain.relations.drafts import RELATIONS  # noqa: E402

OUT_DIR = ROOT / "tests" / "gold" / "relations"
VERDICTS = ("agree", "disagree")


def stratified_sample(rows: list[dict], n: int, seed: int) -> list[dict]:
    """`n` rows (all of them when there are fewer), drawn with `seed`, split
    as evenly as the relations allow: one per relation in turn, so a relation
    with few rows leaves its share to the others instead of shrinking the
    sheet. In the vocabulary's order."""
    rng = random.Random(seed)
    groups = {}
    for relation in RELATIONS:
        group = sorted((r for r in rows if r["relation"] == relation),
                       key=lambda r: str(r["id"]))
        groups[relation] = rng.sample(group, len(group))
    quota = dict.fromkeys(RELATIONS, 0)
    taken = 0
    while taken < n:
        grew = False
        for relation in RELATIONS:
            if taken < n and quota[relation] < len(groups[relation]):
                quota[relation] += 1
                taken += 1
                grew = True
        if not grew:
            break
    return [row for relation in RELATIONS for row in groups[relation][:quota[relation]]]


def score(sheet: dict) -> dict:
    items = sheet["items"]
    judged = [i for i in items if i.get("human") in VERDICTS]
    by: dict[str, dict] = {}
    for item in judged:
        entry = by.setdefault(item["relation"], {"judged": 0, "agree": 0})
        entry["judged"] += 1
        entry["agree"] += item["human"] == "agree"
    agree = sum(e["agree"] for e in by.values())
    return {"items": len(items), "judged": len(judged),
            "unjudged": len(items) - len(judged),
            "complete": len(judged) == len(items),
            "agreement": agree / len(judged) if judged else None,
            "by_relation": by}


def _rows() -> list[dict]:
    from infrastructure.persistence.postgres.connection import connect
    claim = ("{a}.id, {a}.book_id, {a}.path, {a}.text_pt, {a}.stance, {a}.speaker,"
             " {a}.speaker_name, {a}.quote, f{a}.text")
    with connect() as connection:
        rows = connection.execute(
            f"""
            SELECT r.id, r.relation, r.quote_a, r.quote_b, r.note_pt, r.echo_score,
                   {claim.format(a='a')}, {claim.format(a='b')}
              FROM claim_relation r
              JOIN claim a ON a.id = r.claim_a
              JOIN claim b ON b.id = r.claim_b
              JOIN fragment fa ON fa.book_id = a.book_id AND fa.path = a.path
              JOIN fragment fb ON fb.book_id = b.book_id AND fb.path = b.path
             ORDER BY r.id
            """).fetchall()
    keys = ("claim_id", "book_id", "path", "text_pt", "stance", "speaker",
            "speaker_name", "quote", "passage")
    return [{"id": r[0], "relation": r[1], "quote_a": r[2], "quote_b": r[3],
             "note_pt": r[4], "echo_score": float(r[5]),
             "a": dict(zip(keys, r[6:15])), "b": dict(zip(keys, r[15:24])),
             "human": None}
            for r in rows]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sample", type=int, default=40)
    parser.add_argument("--seed", type=int, default=20261122)
    parser.add_argument("--score", type=Path, default=None,
                        help="a judged sheet: print the agreement")
    args = parser.parse_args(argv)

    if args.score is not None:
        result = score(json.loads(args.score.read_text(encoding="utf-8")))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if not result["complete"]:
            print(f"{result['unjudged']} item(s) still without a human verdict",
                  file=sys.stderr)
            return 1
        return 0

    from infrastructure.config.settings import settings
    rows = _rows()
    sample = stratified_sample(rows, args.sample, args.seed)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"audit-{date.today().isoformat()}.json"
    path.write_text(json.dumps({
        "version": settings().acervo_version, "seed": args.seed,
        "relations_in_acervo": len(rows), "items": sample,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(sample)} relations of {len(rows)} -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
