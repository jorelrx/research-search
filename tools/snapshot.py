"""Freezes and compares snapshots of the parsing result for the HTMLs in .cache_gutendex/.

Runs 100% offline (parses straight from the cache, never touches the API). It is
the safety net: any heuristic change that alters the output shows up in the diff.

Usage:
    python tools/snapshot.py --update      # (re)write the baselines
    python tools/snapshot.py               # compare; exits !=0 if anything changed
    python tools/snapshot.py --ids 11 1656 # subset
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from infrastructure.parsing.gutenberg_parser import GutenbergParser  # noqa: E402

CACHE = ROOT / ".cache_gutendex"
SNAP_DIR = ROOT / "tests" / "snapshots"

# Description of each structural family covered by the cache (documentation only).
FAMILIES = {
    "11": "modern semantic (div.chapter + p.poem)",
    "1656": "shallow semantic (dialogue without real chapters)",
    "2680": "semantic + div.footnote notes",
    "15877": "legacy with FNanchor<->Footnote anchors + table TOC",
    "52190": "deep nesting h2->h5",
    "55752": "inverted toc (title h4 / chapter h5)",
    "55201": "critical apparatus (sidenotes, Stephanus, smcap)",
    "43098": "heterogeneous collection (span-based poetry)",
    "22622": "story collection, h1/h2 only, every title confirmed by the toc",
    "23145": "bare text between <br><br>, no <p> (Eça)",
    "40409": "bare text between <br><br>, no <p>, two volumes (Eça)",
    "6342": "chapter titles as plain <p> (Kant, German ordinals + roman)",
    "6698": "plain <p> titles + contents list repeated as <p> (Hegel)",
    "49965": "Word-exported HTML, every line in <span>, 'Chapter One' titles",
}


def ids_from_cache() -> List[str]:
    return sorted((p.stem.replace("-h", "") for p in CACHE.glob("*-h.html")),
                  key=lambda s: int(s) if s.isdigit() else s)


def parse_from_cache(book_id: str) -> Dict[str, Any]:
    """Serializes the parsed structure (bibliographic metadata comes from the
    API and is irrelevant here, so a minimal stand-in dict is used)."""
    html = (CACHE / f"{book_id}-h.html").read_text(encoding="utf-8")
    metadata = {"id": int(book_id) if book_id.isdigit() else 0, "title": ""}
    structure = GutenbergParser().parse(html, metadata)
    return {
        "original_toc": [asdict(e) for e in structure.original_toc],
        "divisions": [asdict(d) for d in structure.divisions],
        "footnotes": [asdict(n) for n in structure.footnotes],
        "diagnostics": asdict(structure.diagnostics),
    }


def snapshot_path(book_id: str) -> Path:
    return SNAP_DIR / f"{book_id}.json"


def serialize(data: Dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--update", action="store_true", help="(re)write the baselines")
    ap.add_argument("--ids", nargs="*", help="subset of ids (default: published manifest)")
    args = ap.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):   # tree/warnings use Unicode; force UTF-8
        reconfig = getattr(stream, "reconfigure", None)
        if reconfig is not None:
            try:
                reconfig(encoding="utf-8")
            except (ValueError, OSError):
                pass

    manifest = SNAP_DIR / "manifest.json"
    if args.update:
        SNAP_DIR.mkdir(parents=True, exist_ok=True)
        ids = args.ids or ids_from_cache()
    elif args.ids:
        ids = args.ids
    else:
        try:
            ids = [str(book) for book in json.loads(
                manifest.read_text(encoding="utf-8"))["books"]]
        except (OSError, ValueError, KeyError, TypeError) as error:
            print(f"cannot read snapshot manifest: {error}", file=sys.stderr)
            return 2
    if not ids:
        print("no books selected for snapshot verification", file=sys.stderr)
        return 2

    divergent: List[str] = []
    for book_id in ids:
        try:
            current = serialize(parse_from_cache(book_id))
        except FileNotFoundError:
            print(f"  MISSING HTML {book_id}")
            divergent.append(book_id)
            continue
        target = snapshot_path(book_id)
        fam = FAMILIES.get(book_id, "?")
        if args.update:
            target.write_text(current, encoding="utf-8")
            print(f"  written {book_id:>6}  [{fam}]")
            continue
        if not target.exists():
            print(f"  MISSING {book_id:>6}  (run --update)")
            divergent.append(book_id)
        elif target.read_text(encoding="utf-8") != current:
            print(f"  DIFFERS {book_id:>6}  [{fam}]")
            divergent.append(book_id)
        else:
            print(f"  ok      {book_id:>6}")

    if args.update:
        if divergent:
            return 1
        books = sorted(int(p.stem) for p in SNAP_DIR.glob("*.json") if p.stem.isdigit())
        manifest.write_text(json.dumps({"books": books}, indent=2) + "\n", encoding="utf-8")
        print(f"\n{len(ids)} baselines written to {SNAP_DIR}")
        return 0
    if divergent:
        print(f"\n{len(divergent)} divergence(s): {', '.join(divergent)}")
        return 1
    print(f"\n{len(ids)} snapshots match")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
